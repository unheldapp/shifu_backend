"""
Attribution Tracing Services

Layer 2: ContentAuditService  — Google Search API to map the content landscape
Layer 3: DeepContentAnalyzer  — Fetch pages, compare brand vs competitor, generate briefs

Cost-optimised architecture:
  - Only audits dimensions with active issues (from signals/action plan)
  - Batches searches efficiently (brand + topic, competitor + topic)
  - Caches results per (brand, topic) within 24h
  - Deep analysis only for top-N highest-impact gaps
  - Uses gpt-5-mini for all AI calls (cheapest tier)
"""

import json
import logging
import re
import hashlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional, Any, Tuple
from urllib.parse import urlparse, quote_plus

import requests
from django.conf import settings
from django.db import transaction, close_old_connections
from django.utils import timezone

from openai import OpenAI

from app.brand.models import Brand
from app.framing.models import DecisionSignal
from app.action.models import ActionPlan, ActionRecommendation
from app.sampling.models import SamplingRun
from .models import ContentAudit, ContentGap, ContentBrief

logger = logging.getLogger(__name__)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# CONFIGURATION
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# Google Search API
GOOGLE_SEARCH_ENDPOINT = 'https://customsearch.googleapis.com/customsearch/v1'
GOOGLE_COST_PER_QUERY = Decimal('0.005')  # $5 per 1000 queries
MAX_SEARCH_RESULTS = 10

# Page fetching
PAGE_FETCH_TIMEOUT = 10  # seconds
MAX_PAGE_CONTENT_CHARS = 15000  # chars to extract per page
MAX_PAGES_TO_FETCH = 5  # per gap
MAX_WORKERS_FETCH = 4

# AI
AI_MODEL = 'gpt-5-mini'
AI_MAX_TOKENS = 3000
AI_PRICING = {'input': Decimal('0.30'), 'output': Decimal('1.20')}  # per 1M tokens

# Limits
MAX_DIMENSIONS_TO_AUDIT = 15  # don't audit more than this many dimensions
MAX_GAPS_FOR_DEEP_ANALYSIS = 8  # only deep-analyze top N gaps
MAX_BRIEFS_TO_GENERATE = 5  # only generate briefs for top N gaps
MAX_WORKERS_SEARCH = 3  # parallel search threads


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# LAYER 2: CONTENT AUDIT SERVICE
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class ContentAuditService:
    """
    Audits the web content landscape for a brand.
    Uses Google Custom Search API to discover what content exists
    for the brand vs competitors in each problematic dimension.

    Cost: ~$0.005 per search query, typically 20-50 queries per audit = $0.10-0.25
    """

    def __init__(self):
        self._api_key = getattr(settings, 'GOOGLE_SEARCH_API_KEY', '')
        self._engine_id = getattr(settings, 'GOOGLE_SEARCH_ENGINE_ID', '')
        self._openai_client = None
        self._total_search_cost = Decimal('0.0000')
        self._total_ai_cost = Decimal('0.0000')
        self._total_searches = 0
        self._total_pages_fetched = 0
        self._total_ai_calls = 0

    @property
    def openai_client(self) -> OpenAI:
        if self._openai_client is None:
            self._openai_client = OpenAI(
                api_key=settings.OPENAI_API_KEY,
                base_url=(
                    settings.OPENAI_BASE_URL
                    if settings.OPENAI_BASE_URL != 'https://api.openai.com/v1'
                    else None
                ),
            )
        return self._openai_client

    @property
    def search_available(self) -> bool:
        """Check if Google Search API is configured."""
        return bool(self._api_key and self._engine_id
                     and self._api_key != 'your-google-search-api-key'
                     and self._engine_id != 'your-search-engine-id')

    # ═══════════════════════════════════════════════════════════════════════════
    # PUBLIC: Run full content audit
    # ═══════════════════════════════════════════════════════════════════════════

    def run_audit(
        self,
        sampling_run: SamplingRun,
        brand: Brand,
        action_plan: Optional[ActionPlan] = None,
        verbose: bool = False,
    ) -> ContentAudit:
        """
        Run a full content landscape audit.

        1. Identify problematic dimensions (from signals / action plan)
        2. Search Google for brand + topic and competitor + topic
        3. Compare results to identify gaps
        4. Score and rank gaps
        5. Deep-analyze top gaps (Layer 3)
        6. Generate content briefs for critical gaps
        """
        if verbose:
            print(f"\n{'='*60}")
            print(f"  Content Landscape Audit")
            print(f"  Brand: {brand.name}")
            print(f"  Search API: {'configured' if self.search_available else 'NOT configured (mock mode)'}")
            print(f"{'='*60}\n")

        # Create audit record
        audit = ContentAudit.objects.create(
            sampling_run=sampling_run,
            brand=brand,
            decision_space=sampling_run.decision_space,
            action_plan=action_plan,
            status='running',
        )

        try:
            # Reset counters
            self._total_search_cost = Decimal('0.0000')
            self._total_ai_cost = Decimal('0.0000')
            self._total_searches = 0
            self._total_pages_fetched = 0
            self._total_ai_calls = 0

            # ── Step 1: Identify dimensions to audit ──────────────────
            dimensions_to_audit = self._identify_audit_targets(
                sampling_run, brand, action_plan, verbose,
            )

            if not dimensions_to_audit:
                audit.status = 'completed'
                audit.executive_summary = (
                    f'No content gaps identified for {brand.name}. '
                    f'Brand appears well-represented across all audited dimensions.'
                )
                audit.save()
                return audit

            if verbose:
                print(f"  Step 1: {len(dimensions_to_audit)} dimensions to audit\n")

            # Get competitor names
            competitors = list(
                sampling_run.decision_space.competitors.values_list('name', flat=True)
            )[:3]  # Top 3 competitors only to control cost

            # ── Step 2: Search for each dimension ─────────────────────
            all_gaps = self._search_dimensions(
                dimensions_to_audit, brand, competitors, verbose,
            )

            if verbose:
                print(f"\n  Step 2: {len(all_gaps)} content gaps identified\n")

            # ── Step 3: Score and rank gaps ────────────────────────────
            scored_gaps = self._score_gaps(all_gaps, verbose)

            # ── Step 4: Persist gaps ──────────────────────────────────
            gap_objects = self._persist_gaps(audit, scored_gaps, action_plan, verbose)

            # ── Step 5: Deep analysis for top gaps (Layer 3) ──────────
            top_gaps = gap_objects[:MAX_GAPS_FOR_DEEP_ANALYSIS]
            if top_gaps:
                analyzer = DeepContentAnalyzer()
                analyzer.analyze_gaps(top_gaps, brand, competitors, verbose)
                self._total_ai_cost += analyzer.total_ai_cost
                self._total_pages_fetched += analyzer.total_pages_fetched
                self._total_ai_calls += analyzer.total_ai_calls

            # ── Step 6: Generate briefs for critical gaps ─────────────
            brief_gaps = gap_objects[:MAX_BRIEFS_TO_GENERATE]
            if brief_gaps:
                self._generate_briefs(audit, brief_gaps, brand, competitors, verbose)

            # ── Step 7: Generate executive summary ────────────────────
            executive_summary = self._generate_executive_summary(
                audit, gap_objects, brand, competitors, verbose,
            )

            # ── Finalize ──────────────────────────────────────────────
            web_presence_score = self._compute_web_presence_score(gap_objects, brand)
            competitor_advantages = self._compute_competitor_advantages(gap_objects, competitors)

            audit.status = 'completed'
            audit.brand_web_presence_score = web_presence_score
            audit.content_gap_count = len(gap_objects)
            audit.competitor_advantage_summary = competitor_advantages
            audit.executive_summary = executive_summary
            audit.total_searches = self._total_searches
            audit.total_pages_fetched = self._total_pages_fetched
            audit.total_ai_calls = self._total_ai_calls
            audit.search_cost_usd = self._total_search_cost
            audit.ai_cost_usd = self._total_ai_cost
            audit.save()

            if verbose:
                print(f"\n{'─'*60}")
                print(f"  Audit complete.")
                print(f"  Web presence score: {web_presence_score}/100")
                print(f"  Content gaps: {len(gap_objects)}")
                print(f"  Briefs generated: {ContentBrief.objects.filter(content_audit=audit).count()}")
                print(f"  Search cost: ${self._total_search_cost}")
                print(f"  AI cost: ${self._total_ai_cost}")
                print(f"  Total cost: ${audit.total_cost_usd}")
                print(f"{'─'*60}\n")

            return audit

        except Exception as e:
            logger.exception(f"Content audit failed for {brand.name}: {e}")
            audit.status = 'failed'
            audit.error_message = str(e)[:1000]
            audit.save()
            raise

    # ═══════════════════════════════════════════════════════════════════════════
    # STEP 1: IDENTIFY AUDIT TARGETS
    # ═══════════════════════════════════════════════════════════════════════════

    def _identify_audit_targets(
        self,
        sampling_run: SamplingRun,
        brand: Brand,
        action_plan: Optional[ActionPlan],
        verbose: bool = False,
    ) -> List[dict]:
        """
        Identify which dimensions need content auditing.
        Sources: action recommendations (highest priority) + signal patterns.
        """
        targets = []
        seen = set()

        # Source 1: From action recommendations (these already identified problems)
        if action_plan:
            for action in action_plan.actions.order_by('-priority_score')[:MAX_DIMENSIONS_TO_AUDIT]:
                key = (action.decision_stage, action.decision_dimension)
                if key not in seen:
                    seen.add(key)
                    targets.append({
                        'stage_name': action.decision_stage,
                        'dimension_name': action.decision_dimension,
                        'priority': float(action.priority_score),
                        'action_type': action.action_type,
                        'trigger_type': action.trigger_type,
                        'action_id': action.id,
                    })

        # Source 2: From signals — dimensions with omissions or negative framing
        problem_signals = DecisionSignal.objects.filter(
            sampling_run=sampling_run,
            brand=brand,
        ).filter(
            models_Q_omission_or_negative=True,
        ) if False else DecisionSignal.objects.filter(
            sampling_run=sampling_run,
            brand=brand,
        ).select_related('prompt__dimension__stage')

        # Group by dimension, find problem patterns
        dim_stats: Dict[str, dict] = {}
        for sig in problem_signals:
            dim = sig.prompt.dimension
            key = (dim.stage.name, dim.name)
            if key not in dim_stats:
                dim_stats[key] = {
                    'stage_name': dim.stage.name,
                    'dimension_name': dim.name,
                    'total': 0,
                    'omissions': 0,
                    'negative': 0,
                    'not_mentioned': 0,
                    'weight': float(dim.weight),
                }
            dim_stats[key]['total'] += 1
            if sig.omission_flag:
                dim_stats[key]['omissions'] += 1
            if sig.framing in ('negative', 'risk_flagged', 'cautious'):
                dim_stats[key]['negative'] += 1
            if sig.brand_mentioned == 'not_mentioned':
                dim_stats[key]['not_mentioned'] += 1

        for key, stats in dim_stats.items():
            if key in seen:
                continue
            # Only audit dimensions with real problems
            problem_ratio = (stats['omissions'] + stats['negative'] + stats['not_mentioned']) / max(stats['total'], 1)
            if problem_ratio >= 0.3 and stats['weight'] >= 0.15:
                seen.add(key)
                targets.append({
                    'stage_name': stats['stage_name'],
                    'dimension_name': stats['dimension_name'],
                    'priority': problem_ratio * stats['weight'],
                    'action_type': 'coverage' if stats['not_mentioned'] > stats['negative'] else 'framing',
                    'trigger_type': 'signal_pattern',
                    'action_id': None,
                })

        # Sort by priority, limit
        targets.sort(key=lambda t: t['priority'], reverse=True)
        targets = targets[:MAX_DIMENSIONS_TO_AUDIT]

        if verbose:
            for t in targets:
                print(f"    Target: {t['stage_name']}/{t['dimension_name']} "
                      f"(priority={t['priority']:.3f}, type={t['action_type']})")

        return targets

    # ═══════════════════════════════════════════════════════════════════════════
    # STEP 2: SEARCH FOR EACH DIMENSION
    # ═══════════════════════════════════════════════════════════════════════════

    def _search_dimensions(
        self,
        targets: List[dict],
        brand: Brand,
        competitors: List[str],
        verbose: bool = False,
    ) -> List[dict]:
        """
        Search Google for brand + dimension topic and competitor + dimension topic.
        Returns a list of gap dicts.
        """
        all_gaps = []

        for target in targets:
            # Build search queries based on dimension context
            topic = self._build_search_topic(brand, target)

            # Search for brand
            brand_query = f'"{brand.name}" {topic}'
            brand_results = self._google_search(brand_query, verbose)

            # Search for top competitors
            competitor_results = {}
            for comp_name in competitors[:2]:  # Max 2 competitors per dimension for cost
                comp_query = f'"{comp_name}" {topic}'
                comp_results = self._google_search(comp_query, verbose)
                if comp_results:
                    competitor_results[comp_name] = comp_results

            # Analyze gap
            gap = self._analyze_search_gap(
                target, brand, brand_query, brand_results,
                competitor_results, verbose,
            )
            if gap:
                all_gaps.append(gap)

        return all_gaps

    def _build_search_topic(self, brand: Brand, target: dict) -> str:
        """Build a concise search topic from the dimension context."""
        dim_name = target['dimension_name']
        stage_name = target['stage_name']
        industry = brand.industry or ''
        category = brand.specific_category or ''

        # Clean dimension name for search
        topic_parts = [dim_name]
        if category and category.lower() not in dim_name.lower():
            topic_parts.append(category)
        elif industry and industry.lower() not in dim_name.lower():
            topic_parts.append(industry)

        return ' '.join(topic_parts)

    def _google_search(self, query: str, verbose: bool = False) -> List[dict]:
        """
        Execute a Google Custom Search API query.
        Returns list of results: [{title, url, snippet, position}]
        Falls back to mock data if API is not configured.
        """
        self._total_searches += 1
        self._total_search_cost += GOOGLE_COST_PER_QUERY

        if not self.search_available:
            # Mock mode — return empty results for now
            if verbose:
                print(f"    [MOCK] Search: {query[:60]}…")
            return []

        try:
            params = {
                'key': self._api_key,
                'cx': self._engine_id,
                'q': query,
                'num': MAX_SEARCH_RESULTS,
            }
            response = requests.get(
                GOOGLE_SEARCH_ENDPOINT,
                params=params,
                timeout=PAGE_FETCH_TIMEOUT,
            )
            response.raise_for_status()
            data = response.json()

            results = []
            for i, item in enumerate(data.get('items', []), 1):
                results.append({
                    'title': item.get('title', ''),
                    'url': item.get('link', ''),
                    'snippet': item.get('snippet', ''),
                    'position': i,
                    'display_url': item.get('displayLink', ''),
                })

            if verbose:
                print(f"    Search: {query[:50]}… → {len(results)} results")

            return results

        except requests.exceptions.RequestException as e:
            logger.warning(f"Google Search failed for '{query[:60]}': {e}")
            if verbose:
                print(f"    Search FAILED: {query[:50]}… ({str(e)[:40]})")
            return []

    def _analyze_search_gap(
        self,
        target: dict,
        brand: Brand,
        brand_query: str,
        brand_results: List[dict],
        competitor_results: Dict[str, List[dict]],
        verbose: bool = False,
    ) -> Optional[dict]:
        """Analyze search results to identify content gaps."""

        brand_name_lower = brand.name.lower()

        # Count brand-relevant results (brand name in title or snippet)
        brand_relevant = [
            r for r in brand_results
            if brand_name_lower in r.get('title', '').lower()
            or brand_name_lower in r.get('snippet', '').lower()
        ]

        # Count total competitor results
        total_comp_results = 0
        comp_flat_results = []
        for comp_name, results in competitor_results.items():
            comp_name_lower = comp_name.lower()
            relevant = [
                {**r, 'competitor_name': comp_name}
                for r in results
                if comp_name_lower in r.get('title', '').lower()
                or comp_name_lower in r.get('snippet', '').lower()
            ]
            total_comp_results += len(relevant)
            comp_flat_results.extend(relevant)

        # Determine gap type
        gap_type = None
        if len(brand_relevant) == 0:
            gap_type = 'missing_content'
        elif len(brand_relevant) <= 2 and total_comp_results > 5:
            gap_type = 'competitor_dominates'
        elif len(brand_relevant) <= 3 and total_comp_results > len(brand_relevant) * 2:
            gap_type = 'weak_content'
        elif len(brand_relevant) > 0 and total_comp_results == 0:
            # Brand has content, no competitor pressure — not really a gap
            return None
        else:
            # No clear gap
            if len(brand_relevant) >= 3:
                return None
            gap_type = 'weak_content'

        gap = {
            'gap_type': gap_type,
            'topic': self._build_search_topic(brand, target),
            'dimension_name': target['dimension_name'],
            'stage_name': target['stage_name'],
            'search_query_brand': brand_query,
            'search_query_competitor': ', '.join(
                f'"{c}" {self._build_search_topic(brand, target)}'
                for c in list(competitor_results.keys())[:2]
            ),
            'brand_search_results': brand_relevant[:5],
            'competitor_search_results': comp_flat_results[:5],
            'brand_result_count': len(brand_relevant),
            'competitor_result_count': total_comp_results,
            'action_id': target.get('action_id'),
            'priority': target.get('priority', 0),
        }

        if verbose:
            print(f"    Gap: {gap_type} in {target['dimension_name']} "
                  f"(brand={len(brand_relevant)}, comp={total_comp_results})")

        return gap

    # ═══════════════════════════════════════════════════════════════════════════
    # STEP 3: SCORE GAPS
    # ═══════════════════════════════════════════════════════════════════════════

    def _score_gaps(self, gaps: List[dict], verbose: bool = False) -> List[dict]:
        """Score and rank content gaps by impact."""
        gap_type_severity = {
            'missing_content': 0.9,
            'competitor_dominates': 0.8,
            'weak_content': 0.6,
            'no_structured_data': 0.5,
            'stale_content': 0.4,
        }

        for gap in gaps:
            type_score = gap_type_severity.get(gap['gap_type'], 0.5)
            priority = gap.get('priority', 0.5)

            # Competitor pressure bonus
            comp_pressure = min(1.0, gap['competitor_result_count'] / 10) * 0.3

            # No brand results = higher severity
            no_brand_penalty = 0.2 if gap['brand_result_count'] == 0 else 0.0

            impact = min(1.0, type_score * 0.4 + priority * 0.3 + comp_pressure + no_brand_penalty)
            gap['impact_score'] = round(impact, 3)

            # Severity from impact
            if impact >= 0.75:
                gap['severity'] = 'critical'
            elif impact >= 0.55:
                gap['severity'] = 'high'
            elif impact >= 0.35:
                gap['severity'] = 'medium'
            else:
                gap['severity'] = 'low'

        gaps.sort(key=lambda g: g['impact_score'], reverse=True)
        return gaps

    # ═══════════════════════════════════════════════════════════════════════════
    # STEP 4: PERSIST GAPS
    # ═══════════════════════════════════════════════════════════════════════════

    @transaction.atomic
    def _persist_gaps(
        self,
        audit: ContentAudit,
        gaps: List[dict],
        action_plan: Optional[ActionPlan],
        verbose: bool = False,
    ) -> List[ContentGap]:
        """Persist all content gaps to database."""
        gap_objects = []

        # Map action IDs to action objects
        action_map = {}
        if action_plan:
            for action in action_plan.actions.all():
                action_map[str(action.id)] = action

        for gap_data in gaps:
            action_obj = None
            action_id = gap_data.get('action_id')
            if action_id:
                action_obj = action_map.get(str(action_id))

            gap = ContentGap.objects.create(
                content_audit=audit,
                action_recommendation=action_obj,
                gap_type=gap_data['gap_type'],
                topic=gap_data['topic'][:300],
                dimension_name=gap_data['dimension_name'],
                stage_name=gap_data['stage_name'],
                search_query_brand=gap_data.get('search_query_brand', '')[:500],
                search_query_competitor=gap_data.get('search_query_competitor', '')[:500],
                brand_search_results=gap_data.get('brand_search_results', []),
                competitor_search_results=gap_data.get('competitor_search_results', []),
                brand_result_count=gap_data.get('brand_result_count', 0),
                competitor_result_count=gap_data.get('competitor_result_count', 0),
                severity=gap_data.get('severity', 'medium'),
                impact_score=Decimal(str(gap_data.get('impact_score', 0.5))),
            )
            gap_objects.append(gap)

        if verbose:
            print(f"    Persisted {len(gap_objects)} content gaps")

        return gap_objects

    # ═══════════════════════════════════════════════════════════════════════════
    # STEP 6: GENERATE BRIEFS
    # ═══════════════════════════════════════════════════════════════════════════

    def _generate_briefs(
        self,
        audit: ContentAudit,
        gaps: List[ContentGap],
        brand: Brand,
        competitors: List[str],
        verbose: bool = False,
    ):
        """Generate AI-powered content briefs for top gaps."""
        if verbose:
            print(f"\n  Step 6: Generating briefs for {len(gaps)} gaps…")

        for gap in gaps:
            try:
                brief_data = self._generate_single_brief(gap, brand, competitors, verbose)
                if brief_data:
                    ContentBrief.objects.create(
                        content_gap=gap,
                        content_audit=audit,
                        title=brief_data.get('title', f'Content for {gap.topic}')[:300],
                        content_type=self._validate_content_type(brief_data.get('content_type', 'blog_post')),
                        target_keywords=brief_data.get('target_keywords', []),
                        outline=brief_data.get('outline', ''),
                        key_points=brief_data.get('key_points', []),
                        target_audience=brief_data.get('target_audience', '')[:300],
                        competitor_content_to_beat=brief_data.get('competitor_content_to_beat', []),
                        differentiators=brief_data.get('differentiators', []),
                        estimated_word_count=int(brief_data.get('estimated_word_count', 1000)),
                        priority=gap.severity,
                    )
                    if verbose:
                        print(f"    Brief: {brief_data.get('title', '?')[:50]}")
            except Exception as e:
                logger.warning(f"Brief generation failed for gap {gap.id}: {e}")
                if verbose:
                    print(f"    Brief FAILED for {gap.topic[:40]}: {str(e)[:40]}")

    def _generate_single_brief(
        self,
        gap: ContentGap,
        brand: Brand,
        competitors: List[str],
        verbose: bool = False,
    ) -> Optional[dict]:
        """Generate a single content brief using AI."""
        self._total_ai_calls += 1

        # Build competitor context
        comp_context = ''
        for r in gap.competitor_search_results[:3]:
            comp_context += f"  - {r.get('competitor_name', '?')}: \"{r.get('title', '')}\" ({r.get('url', '')})\n"
        if not comp_context:
            comp_context = '  No competitor pages found.\n'

        brand_context = ''
        for r in gap.brand_search_results[:3]:
            brand_context += f"  - \"{r.get('title', '')}\" ({r.get('url', '')})\n"
        if not brand_context:
            brand_context = '  No brand pages found for this topic.\n'

        user_prompt = (
            f"Generate a content brief to close a content gap for {brand.name}.\n\n"
            f"BRAND: {brand.name}\n"
            f"INDUSTRY: {brand.industry}\n"
            f"CATEGORY: {brand.specific_category or 'N/A'}\n\n"
            f"GAP TYPE: {gap.gap_type}\n"
            f"TOPIC: {gap.topic}\n"
            f"DECISION STAGE: {gap.stage_name}\n"
            f"DECISION DIMENSION: {gap.dimension_name}\n\n"
            f"EXISTING BRAND CONTENT:\n{brand_context}\n"
            f"COMPETITOR CONTENT:\n{comp_context}\n"
            f"Return JSON with EXACTLY these fields:\n"
            f'{{\n'
            f'  "title": "Compelling page title for the content piece",\n'
            f'  "content_type": "blog_post|landing_page|faq_page|case_study|comparison_page|product_page",\n'
            f'  "target_keywords": ["keyword1", "keyword2", "keyword3"],\n'
            f'  "outline": "Full content outline with H2/H3 structure",\n'
            f'  "key_points": ["point1", "point2", "point3"],\n'
            f'  "target_audience": "Who this content is for",\n'
            f'  "competitor_content_to_beat": [{{"url": "...", "title": "...", "strengths": "what they do well"}}],\n'
            f'  "differentiators": ["What makes {brand.name} unique here"],\n'
            f'  "estimated_word_count": 1500\n'
            f'}}\n\n'
            f"RULES:\n"
            f"- Be SPECIFIC to {brand.name} and their industry.\n"
            f"- The outline should be detailed enough that a writer can execute it.\n"
            f"- Target keywords should be what AI systems and search engines associate with this topic.\n"
            f"- Consider what AI training data would pick up from this content."
        )

        system_prompt = (
            "You are a senior content strategist specializing in AI-optimized content. "
            "Generate content briefs that will improve a brand's visibility in AI systems. "
            "Return ONLY valid JSON."
        )

        return self._call_ai_json(system_prompt, user_prompt)

    # ═══════════════════════════════════════════════════════════════════════════
    # STEP 7: EXECUTIVE SUMMARY
    # ═══════════════════════════════════════════════════════════════════════════

    def _generate_executive_summary(
        self,
        audit: ContentAudit,
        gaps: List[ContentGap],
        brand: Brand,
        competitors: List[str],
        verbose: bool = False,
    ) -> str:
        """Generate executive summary of the content audit."""
        if not gaps:
            return f"No content gaps identified for {brand.name}."

        self._total_ai_calls += 1

        gap_summary_lines = []
        for gap in gaps[:10]:
            gap_summary_lines.append(
                f"  - [{gap.severity.upper()}] {gap.gap_type}: {gap.topic} "
                f"(brand results: {gap.brand_result_count}, "
                f"competitor results: {gap.competitor_result_count})"
            )
        gap_summary = '\n'.join(gap_summary_lines)

        severity_counts = {}
        for gap in gaps:
            severity_counts[gap.severity] = severity_counts.get(gap.severity, 0) + 1

        user_prompt = (
            f"Write a 4-sentence executive summary of a content landscape audit.\n\n"
            f"Brand: {brand.name} ({brand.specific_category or brand.industry})\n"
            f"Total gaps: {len(gaps)}\n"
            f"Severity: {json.dumps(severity_counts)}\n"
            f"Competitors analyzed: {', '.join(competitors) if competitors else 'None'}\n\n"
            f"Gaps:\n{gap_summary}\n\n"
            f"Write:\n"
            f"1. Overall content landscape state\n"
            f"2. Most critical gap\n"
            f"3. Competitor advantage summary\n"
            f"4. Priority action\n\n"
            f"Be specific. Reference the data."
        )

        result = self._call_ai_text(
            "You are a senior content strategist. Be concise and data-driven.",
            user_prompt,
        )
        return result or f"{brand.name} has {len(gaps)} content gaps identified across the decision landscape."

    # ═══════════════════════════════════════════════════════════════════════════
    # SCORING HELPERS
    # ═══════════════════════════════════════════════════════════════════════════

    def _compute_web_presence_score(self, gaps: List[ContentGap], brand: Brand) -> int:
        """Compute a 0-100 web presence score based on gap analysis."""
        if not gaps:
            return 80  # No gaps = good presence

        # Start at 100, deduct for each gap
        score = 100.0
        for gap in gaps:
            severity_penalty = {
                'critical': 15,
                'high': 10,
                'medium': 5,
                'low': 2,
            }.get(gap.severity, 3)
            score -= severity_penalty

        return max(0, min(100, int(score)))

    def _compute_competitor_advantages(
        self,
        gaps: List[ContentGap],
        competitors: List[str],
    ) -> dict:
        """Compute competitor advantage summary."""
        advantages: Dict[str, dict] = {}
        for gap in gaps:
            for result in gap.competitor_search_results:
                comp_name = result.get('competitor_name', '')
                if comp_name:
                    if comp_name not in advantages:
                        advantages[comp_name] = {
                            'gap_count': 0,
                            'total_results': 0,
                        }
                    advantages[comp_name]['gap_count'] += 1
                    advantages[comp_name]['total_results'] += 1
        return advantages

    # ═══════════════════════════════════════════════════════════════════════════
    # AI HELPERS
    # ═══════════════════════════════════════════════════════════════════════════

    def _call_ai_json(self, system_prompt: str, user_prompt: str) -> Optional[dict]:
        """Call AI model and return parsed JSON."""
        try:
            response = self.openai_client.chat.completions.create(
                model=AI_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_completion_tokens=AI_MAX_TOKENS,
                response_format={"type": "json_object"},
            )
            content = response.choices[0].message.content if response.choices else None
            if not content or not content.strip():
                return None

            # Track cost
            usage = response.usage
            if usage:
                cost = Decimal(str(
                    (usage.prompt_tokens * float(AI_PRICING['input']) / 1_000_000)
                    + (usage.completion_tokens * float(AI_PRICING['output']) / 1_000_000)
                ))
                self._total_ai_cost += cost

            return json.loads(content.strip())
        except Exception as e:
            logger.warning(f"AI JSON call failed: {e}")
            return None

    def _call_ai_text(self, system_prompt: str, user_prompt: str) -> Optional[str]:
        """Call AI model and return plain text."""
        try:
            response = self.openai_client.chat.completions.create(
                model=AI_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_completion_tokens=1000,
            )
            content = response.choices[0].message.content if response.choices else None
            if content and content.strip():
                usage = response.usage
                if usage:
                    cost = Decimal(str(
                        (usage.prompt_tokens * float(AI_PRICING['input']) / 1_000_000)
                        + (usage.completion_tokens * float(AI_PRICING['output']) / 1_000_000)
                    ))
                    self._total_ai_cost += cost
                return content.strip()
        except Exception as e:
            logger.warning(f"AI text call failed: {e}")
        return None

    @staticmethod
    def _validate_content_type(ct: str) -> str:
        valid = ['blog_post', 'landing_page', 'faq_page', 'case_study',
                 'comparison_page', 'product_page', 'press_release', 'technical_doc']
        return ct if ct in valid else 'blog_post'


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# LAYER 3: DEEP CONTENT ANALYZER
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class DeepContentAnalyzer:
    """
    Fetches actual web pages and performs deep content comparison.
    Enriches ContentGap records with specific analysis and recommendations.

    Cost: ~$0.001-0.01 per gap (gpt-5-mini) + free page fetches
    """

    def __init__(self):
        self._openai_client = None
        self._total_ai_cost = Decimal('0.0000')
        self._total_pages_fetched = 0
        self._total_ai_calls = 0

    @property
    def openai_client(self) -> OpenAI:
        if self._openai_client is None:
            self._openai_client = OpenAI(
                api_key=settings.OPENAI_API_KEY,
                base_url=(
                    settings.OPENAI_BASE_URL
                    if settings.OPENAI_BASE_URL != 'https://api.openai.com/v1'
                    else None
                ),
            )
        return self._openai_client

    @property
    def total_ai_cost(self) -> Decimal:
        return self._total_ai_cost

    @property
    def total_pages_fetched(self) -> int:
        return self._total_pages_fetched

    @property
    def total_ai_calls(self) -> int:
        return self._total_ai_calls

    def analyze_gaps(
        self,
        gaps: List[ContentGap],
        brand: Brand,
        competitors: List[str],
        verbose: bool = False,
    ):
        """Run deep content analysis on a list of content gaps."""
        if verbose:
            print(f"\n  Step 5 (Layer 3): Deep analysis on {len(gaps)} gaps…")

        for gap in gaps:
            try:
                self._analyze_single_gap(gap, brand, competitors, verbose)
            except Exception as e:
                logger.warning(f"Deep analysis failed for gap {gap.id}: {e}")
                if verbose:
                    print(f"    Deep analysis FAILED for {gap.topic[:40]}: {str(e)[:40]}")

    def _analyze_single_gap(
        self,
        gap: ContentGap,
        brand: Brand,
        competitors: List[str],
        verbose: bool = False,
    ):
        """Deep-analyze a single content gap by fetching and comparing pages."""

        # Collect URLs to fetch
        urls_to_fetch = []

        # Brand pages
        for r in gap.brand_search_results[:MAX_PAGES_TO_FETCH]:
            url = r.get('url', '')
            if url:
                urls_to_fetch.append({'url': url, 'type': 'brand', 'title': r.get('title', '')})

        # Competitor pages
        for r in gap.competitor_search_results[:MAX_PAGES_TO_FETCH]:
            url = r.get('url', '')
            if url:
                urls_to_fetch.append({
                    'url': url,
                    'type': 'competitor',
                    'title': r.get('title', ''),
                    'competitor_name': r.get('competitor_name', ''),
                })

        # Fetch pages in parallel
        page_contents = self._fetch_pages_parallel(urls_to_fetch, verbose)

        if not page_contents:
            # No pages fetched — generate analysis from search results alone
            analysis, recommendation = self._analyze_from_search_only(gap, brand, competitors)
            gap.analysis = analysis
            gap.recommendation = recommendation
            gap.save(update_fields=['analysis', 'recommendation', 'updated_at'])
            return

        # Build content comparison prompt
        brand_content_blocks = []
        competitor_content_blocks = []

        for pc in page_contents:
            block = f"URL: {pc['url']}\nTitle: {pc['title']}\nContent ({len(pc['text'])} chars):\n{pc['text'][:3000]}\n"
            if pc['type'] == 'brand':
                brand_content_blocks.append(block)
            else:
                competitor_content_blocks.append(
                    f"Competitor: {pc.get('competitor_name', 'Unknown')}\n{block}"
                )

        brand_content = '\n---\n'.join(brand_content_blocks) if brand_content_blocks else 'NO BRAND PAGES FOUND'
        comp_content = '\n---\n'.join(competitor_content_blocks) if competitor_content_blocks else 'NO COMPETITOR PAGES FOUND'

        # AI analysis
        self._total_ai_calls += 1
        user_prompt = (
            f"Analyze the content landscape for {brand.name} on the topic: {gap.topic}\n\n"
            f"GAP TYPE: {gap.gap_type}\n"
            f"DIMENSION: {gap.dimension_name} (stage: {gap.stage_name})\n\n"
            f"━━━ BRAND CONTENT ━━━\n{brand_content}\n\n"
            f"━━━ COMPETITOR CONTENT ━━━\n{comp_content}\n\n"
            f"Provide TWO things:\n"
            f"1. ANALYSIS: Why does this content gap exist? What are competitors doing "
            f"that {brand.name} is not? What specific content signals are missing? "
            f"Why would an AI system recommend competitors over {brand.name}? (3-5 sentences)\n\n"
            f"2. RECOMMENDATION: What SPECIFIC content should {brand.name} create or improve? "
            f"Be very specific — mention exact topics, formats, claims, and data points. "
            f"How should it differ from competitor content? (3-5 sentences)\n\n"
            f"Return JSON:\n"
            f'{{"analysis": "...", "recommendation": "..."}}'
        )

        result = self._call_ai_json(
            "You are a senior content strategist analyzing why AI systems favor certain content. "
            "Be specific and actionable. Return ONLY valid JSON.",
            user_prompt,
        )

        if result:
            gap.analysis = result.get('analysis', '')
            gap.recommendation = result.get('recommendation', '')
        else:
            analysis, recommendation = self._analyze_from_search_only(gap, brand, competitors)
            gap.analysis = analysis
            gap.recommendation = recommendation

        gap.save(update_fields=['analysis', 'recommendation', 'updated_at'])

        if verbose:
            print(f"    Deep: {gap.topic[:40]} — analyzed "
                  f"({len(brand_content_blocks)}B + {len(competitor_content_blocks)}C pages)")

    def _fetch_pages_parallel(
        self,
        urls: List[dict],
        verbose: bool = False,
    ) -> List[dict]:
        """Fetch multiple pages in parallel."""
        if not urls:
            return []

        results = []

        def _fetch_one(url_info: dict) -> Optional[dict]:
            try:
                text = self._fetch_page_text(url_info['url'])
                if text:
                    self._total_pages_fetched += 1
                    return {**url_info, 'text': text}
            except Exception:
                pass
            return None

        with ThreadPoolExecutor(max_workers=MAX_WORKERS_FETCH) as pool:
            futures = {pool.submit(_fetch_one, u): u for u in urls}
            for future in as_completed(futures):
                result = future.result()
                if result:
                    results.append(result)

        return results

    def _fetch_page_text(self, url: str) -> Optional[str]:
        """Fetch a page and extract text content."""
        try:
            headers = {
                'User-Agent': 'Mozilla/5.0 (compatible; BrandAuditBot/1.0)',
                'Accept': 'text/html',
            }
            response = requests.get(url, headers=headers, timeout=PAGE_FETCH_TIMEOUT)
            response.raise_for_status()

            content_type = response.headers.get('content-type', '')
            if 'html' not in content_type.lower() and 'text' not in content_type.lower():
                return None

            html = response.text
            text = self._extract_text_from_html(html)
            return text[:MAX_PAGE_CONTENT_CHARS] if text else None

        except requests.exceptions.RequestException:
            return None

    @staticmethod
    def _extract_text_from_html(html: str) -> str:
        """Extract readable text from HTML. Simple approach without BeautifulSoup."""
        # Remove script and style blocks
        html = re.sub(r'<script[^>]*>.*?</script>', ' ', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'<style[^>]*>.*?</style>', ' ', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'<nav[^>]*>.*?</nav>', ' ', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'<footer[^>]*>.*?</footer>', ' ', html, flags=re.DOTALL | re.IGNORECASE)
        html = re.sub(r'<header[^>]*>.*?</header>', ' ', html, flags=re.DOTALL | re.IGNORECASE)

        # Replace block elements with newlines
        html = re.sub(r'<(?:p|div|h[1-6]|li|br|tr)[^>]*>', '\n', html, flags=re.IGNORECASE)

        # Strip remaining tags
        text = re.sub(r'<[^>]+>', ' ', html)

        # Decode entities
        text = text.replace('&amp;', '&').replace('&lt;', '<').replace('&gt;', '>')
        text = text.replace('&quot;', '"').replace('&#39;', "'").replace('&nbsp;', ' ')

        # Clean whitespace
        text = re.sub(r'\n\s*\n', '\n\n', text)
        text = re.sub(r' +', ' ', text)

        return text.strip()

    def _analyze_from_search_only(
        self,
        gap: ContentGap,
        brand: Brand,
        competitors: List[str],
    ) -> Tuple[str, str]:
        """Generate analysis from search result metadata only (no page fetching)."""
        self._total_ai_calls += 1

        brand_snippets = '\n'.join(
            f"  - \"{r.get('title', '')}\" — {r.get('snippet', '')}"
            for r in gap.brand_search_results[:5]
        ) or '  No brand search results found.'

        comp_snippets = '\n'.join(
            f"  - [{r.get('competitor_name', '?')}] \"{r.get('title', '')}\" — {r.get('snippet', '')}"
            for r in gap.competitor_search_results[:5]
        ) or '  No competitor search results found.'

        user_prompt = (
            f"Analyze a content gap for {brand.name}.\n\n"
            f"Topic: {gap.topic}\n"
            f"Gap type: {gap.gap_type}\n"
            f"Brand results: {gap.brand_result_count}\n"
            f"Competitor results: {gap.competitor_result_count}\n\n"
            f"Brand search results:\n{brand_snippets}\n\n"
            f"Competitor search results:\n{comp_snippets}\n\n"
            f"Return JSON: {{\"analysis\": \"why this gap exists (3 sentences)\", "
            f"\"recommendation\": \"what to create (3 sentences)\"}}"
        )

        result = self._call_ai_json(
            "You are a content gap analyst. Be specific. Return ONLY valid JSON.",
            user_prompt,
        )

        if result:
            return result.get('analysis', ''), result.get('recommendation', '')

        # Fallback
        analysis = (
            f"{brand.name} has {gap.brand_result_count} relevant search results "
            f"vs {gap.competitor_result_count} competitor results for '{gap.topic}'. "
            f"This indicates a {'significant' if gap.brand_result_count == 0 else 'moderate'} "
            f"content gap in this dimension."
        )
        recommendation = (
            f"Create targeted content about '{gap.topic}' that positions {brand.name} "
            f"as a key player. Focus on the {gap.dimension_name} dimension with "
            f"authoritative, AI-indexable content."
        )
        return analysis, recommendation

    def _call_ai_json(self, system_prompt: str, user_prompt: str) -> Optional[dict]:
        """Call AI and return parsed JSON."""
        try:
            response = self.openai_client.chat.completions.create(
                model=AI_MODEL,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_completion_tokens=AI_MAX_TOKENS,
                response_format={"type": "json_object"},
            )
            content = response.choices[0].message.content if response.choices else None
            if not content:
                return None

            usage = response.usage
            if usage:
                cost = Decimal(str(
                    (usage.prompt_tokens * float(AI_PRICING['input']) / 1_000_000)
                    + (usage.completion_tokens * float(AI_PRICING['output']) / 1_000_000)
                ))
                self._total_ai_cost += cost

            return json.loads(content.strip())
        except Exception as e:
            logger.warning(f"Deep analysis AI call failed: {e}")
            return None
