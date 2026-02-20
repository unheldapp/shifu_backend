"""
Brand Enrichment Service
========================

Runs automatically when a brand is onboarded. Performs:

1. AI Web Research    — Gathers brand intelligence (summary, market position,
                        differentiators, buyer concerns, review themes)
2. Competitor Discovery — Finds real competitors (region-aware) via web search
3. Brand Profile Fill  — Enriches missing fields (value_proposition,
                         primary_audience) using AI
4. Decision Space Init — Auto-creates the first Decision Space with stages
                         and dimensions (prompts are managed manually)

The full pipeline is orchestrated by `enrich_brand()`.
"""
import logging
from typing import Dict, Any, List, Optional

from django.utils import timezone
from django.db import transaction

from .models import Brand

logger = logging.getLogger(__name__)


class BrandEnrichmentService:
    """
    AI-powered brand enrichment that runs at onboarding time.
    Feeds into prompt generation, competitor tracking, and influence scoring.
    """

    def __init__(self):
        from app.decisionspace.services import OpenAIService
        self._ai = OpenAIService()

    # ═══════════════════════════════════════════════════════════════════════
    #  Public API
    # ═══════════════════════════════════════════════════════════════════════

    ENRICHMENT_STEPS = [
        {'key': 'research', 'label': 'Researching brand intelligence'},
        {'key': 'competitor_discovery', 'label': 'Discovering competitors'},
        {'key': 'profile_fill', 'label': 'Enriching brand profile'},
        {'key': 'decision_space_creation', 'label': 'Creating decision space'},
    ]

    def _update_progress(self, brand: Brand, step_key: str, step_status: str = 'running'):
        """Update enrichment progress in brand.metadata for real-time tracking."""
        meta = brand.metadata or {}
        progress = meta.get('enrichment_progress', {})
        progress['current_step'] = step_key
        progress['current_step_status'] = step_status
        completed = progress.get('steps_completed', [])
        if step_status == 'completed' and step_key not in completed:
            completed.append(step_key)
        progress['steps_completed'] = completed
        progress['total_steps'] = len(self.ENRICHMENT_STEPS)
        progress['completed_count'] = len(completed)
        meta['enrichment_progress'] = progress
        brand.metadata = meta
        brand.save(update_fields=['metadata'])

    def enrich_brand(self, brand: Brand) -> Dict[str, Any]:
        """
        Full enrichment pipeline for a brand.

        Steps:
          1. AI brand research (web search → structured profile)
          2. Region-aware competitor discovery
          3. Fill missing brand fields from AI research
          4. Auto-create decision space (stages + dimensions)

        Returns a summary dict with enrichment results.
        """
        logger.info("Starting enrichment for brand: %s", brand.name)
        brand.enrichment_status = 'running'
        brand.save(update_fields=['enrichment_status'])

        summary: Dict[str, Any] = {
            'brand': brand.name,
            'steps_completed': [],
            'errors': [],
        }

        try:
            # ── Step 1: AI Research ──
            self._update_progress(brand, 'research')
            research = self._research_brand(brand)
            summary['research'] = {
                'brand_summary': research.get('brand_summary', '')[:200],
                'products_found': len(research.get('products', [])),
                'buyer_concerns': len(research.get('buyer_concerns', [])),
            }
            summary['steps_completed'].append('research')
            self._update_progress(brand, 'research', 'completed')

            # ── Step 2: Competitor Discovery ──
            self._update_progress(brand, 'competitor_discovery')
            competitors = self._discover_competitors(brand, research)
            summary['competitors'] = [c['name'] for c in competitors]
            summary['steps_completed'].append('competitor_discovery')
            self._update_progress(brand, 'competitor_discovery', 'completed')

            # ── Step 3: Fill Brand Profile ──
            self._update_progress(brand, 'profile_fill')
            self._fill_brand_profile(brand, research, competitors)
            summary['steps_completed'].append('profile_fill')
            self._update_progress(brand, 'profile_fill', 'completed')

            # ── Step 4: Auto-create Decision Space (stages + dimensions) ──
            self._update_progress(brand, 'decision_space_creation')
            space_result = self._auto_create_decision_space(brand, research, competitors)
            summary['decision_space'] = space_result
            summary['steps_completed'].append('decision_space_creation')
            self._update_progress(brand, 'decision_space_creation', 'completed')

            # Mark enrichment complete
            brand.enrichment_status = 'completed'
            brand.enriched_at = timezone.now()
            brand.save(update_fields=['enrichment_status', 'enriched_at'])

            logger.info("Enrichment complete for %s: %s", brand.name, summary['steps_completed'])

        except Exception as exc:
            logger.exception("Enrichment failed for %s: %s", brand.name, exc)
            brand.enrichment_status = 'failed'
            brand.save(update_fields=['enrichment_status'])
            summary['errors'].append(str(exc))

        return summary

    # ═══════════════════════════════════════════════════════════════════════
    #  Step 1: AI Brand Research
    # ═══════════════════════════════════════════════════════════════════════

    def _research_brand(self, brand: Brand) -> Dict[str, Any]:
        """Use AI + web search to build a comprehensive brand profile."""
        logger.info("[%s] Step 1: AI brand research", brand.name)

        specific_category = brand.specific_category or brand.get_industry_display()
        products = brand.key_products or []

        # Include location context in the research query
        location_hint = ''
        if brand.country:
            location_hint = f" based in {brand.country}"
            if brand.city:
                location_hint = f" based in {brand.city}, {brand.country}"

        research = self._ai.research_brand_context(
            brand_name=brand.name,
            specific_category=specific_category,
            website=brand.website or '',
            products=products,
            description=(brand.description or '') + location_hint,
        )

        # Store full research in ai_enrichment
        brand.ai_enrichment = research
        brand.save(update_fields=['ai_enrichment'])

        return research

    # ═══════════════════════════════════════════════════════════════════════
    #  Step 2: Region-Aware Competitor Discovery
    # ═══════════════════════════════════════════════════════════════════════

    def _discover_competitors(
        self, brand: Brand, research: Dict[str, Any]
    ) -> List[Dict[str, str]]:
        """
        Discover competitors using AI, factoring in the brand's location
        and operating regions for geo-specific results.
        """
        logger.info("[%s] Step 2: Competitor discovery", brand.name)

        specific_category = brand.specific_category or brand.get_industry_display()

        # Build region-aware search query
        region_context = ''
        if brand.country:
            region_context = f" in {brand.country}"
        if brand.operating_regions:
            region_context += f" (operating in: {', '.join(brand.operating_regions[:5])})"

        # Seed with user-provided known competitors
        seed_competitors = brand.known_competitors or []

        competitors = self._ai.discover_competitors(
            brand_name=brand.name,
            specific_category=specific_category,
            region_context=region_context,
            seed_competitors=seed_competitors,
            brand_products=brand.key_products or research.get('products', []),
        )

        return competitors

    # ═══════════════════════════════════════════════════════════════════════
    #  Step 3: Fill Missing Brand Fields
    # ═══════════════════════════════════════════════════════════════════════

    def _fill_brand_profile(
        self,
        brand: Brand,
        research: Dict[str, Any],
        competitors: List[Dict[str, str]],
    ):
        """
        Fill missing Brand fields from AI research results.
        Only fills fields that are currently empty — never overwrites user data.
        """
        logger.info("[%s] Step 3: Fill brand profile", brand.name)

        update_fields = []

        # ── Merged single-call for value_proposition + primary_audience ──
        needs_vp = not brand.value_proposition
        needs_audience = not brand.primary_audience

        differentiators = research.get('key_differentiators', [])
        market_pos = research.get('market_position', '')
        buyer_concerns = research.get('buyer_concerns', [])
        category = brand.specific_category or brand.get_industry_display()

        if needs_vp and needs_audience and (differentiators or market_pos) and buyer_concerns:
            # Try a single merged LLM call returning both fields as JSON
            try:
                system = "You are a brand strategist. Return valid JSON with two fields."
                user = (
                    f"Brand: {brand.name}\n"
                    f"Category: {category}\n"
                    f"Location: {brand.location_display}\n"
                    f"Market position: {market_pos}\n"
                    f"Key differentiators: {', '.join(differentiators[:5])}\n"
                    f"Buyer concerns: {', '.join(buyer_concerns[:6])}\n"
                    f"Products: {', '.join((brand.key_products or [])[:5])}\n"
                    f'Return JSON: {{"value_proposition": "1-2 sentences", '
                    f'"primary_audience": "1-2 sentences"}}'
                )
                raw = self._ai._chat(system, user, max_tokens=400)
                parsed = self._ai._safe_json(raw)
                if isinstance(parsed, dict):
                    vp = parsed.get('value_proposition', '').strip()
                    pa = parsed.get('primary_audience', '').strip()
                    if vp and len(vp) > 10:
                        brand.value_proposition = vp
                        update_fields.append('value_proposition')
                        needs_vp = False
                    if pa and len(pa) > 10:
                        brand.primary_audience = pa
                        update_fields.append('primary_audience')
                        needs_audience = False
                    logger.info("[%s] Merged profile fill succeeded", brand.name)
                else:
                    raise ValueError("Merged call did not return a valid dict")
            except Exception as exc:
                logger.warning(
                    "[%s] Merged profile fill failed (%s) — falling back to individual calls",
                    brand.name, exc,
                )

        # ── Fallback: individual calls for whichever fields are still empty ──
        if needs_vp:
            if differentiators or market_pos:
                try:
                    brand.value_proposition = self._ai._chat(
                        "You are a brand strategist. Write a concise 1-2 sentence value proposition.",
                        f"Brand: {brand.name}\n"
                        f"Category: {category}\n"
                        f"Market position: {market_pos}\n"
                        f"Key differentiators: {', '.join(differentiators[:5])}\n"
                        f"Write a clear, concise value proposition (1-2 sentences max).",
                        max_tokens=200,
                    )
                    update_fields.append('value_proposition')
                except Exception as exc:
                    logger.warning("[%s] Value proposition generation failed: %s", brand.name, exc)

        if needs_audience:
            if buyer_concerns:
                try:
                    brand.primary_audience = self._ai._chat(
                        "You are a market researcher. Describe the primary target audience in 1-2 sentences.",
                        f"Brand: {brand.name}\n"
                        f"Category: {category}\n"
                        f"Location: {brand.location_display}\n"
                        f"Buyer concerns: {', '.join(buyer_concerns[:6])}\n"
                        f"Products: {', '.join((brand.key_products or [])[:5])}\n"
                        f"Describe the primary target audience in 1-2 sentences.",
                        max_tokens=200,
                    )
                    update_fields.append('primary_audience')
                except Exception as exc:
                    logger.warning("[%s] Primary audience generation failed: %s", brand.name, exc)

        # Key products
        if not brand.key_products and research.get('products'):
            brand.key_products = research['products'][:10]
            update_fields.append('key_products')

        # Description
        if not brand.description and research.get('brand_summary'):
            brand.description = research['brand_summary']
            update_fields.append('description')

        if update_fields:
            brand.save(update_fields=update_fields)
            logger.info("[%s] Filled fields: %s", brand.name, update_fields)

    # ═══════════════════════════════════════════════════════════════════════
    #  Step 4: Auto-Create Decision Space
    # ═══════════════════════════════════════════════════════════════════════

    def _auto_create_decision_space(
        self,
        brand: Brand,
        research: Dict[str, Any],
        competitors: List[Dict[str, str]],
    ) -> Dict[str, Any]:
        """
        Auto-create a Decision Space with stages and dimensions.
        Prompts are managed manually via the prompt management UI.
        """
        from app.decisionspace.models import (
            DecisionSpace, DecisionStage, DecisionDimension,
            CompetitorContext,
        )
        logger.info("[%s] Step 4: Auto-create decision space", brand.name)

        # Check if an active decision space already exists
        existing = DecisionSpace.objects.filter(brand=brand, is_active=True).first()
        if existing:
            logger.info("[%s] Active decision space already exists (id=%s)", brand.name, existing.id)
            # Still persist competitors
            self._persist_competitors(existing, competitors)
            return {
                'id': existing.id,
                'version': existing.version,
                'status': 'already_exists',
                'competitors_added': len(competitors),
            }

        specific_category = brand.specific_category or brand.get_industry_display()
        target_market = brand.target_markets[0] if brand.target_markets else 'B2C'

        # ── Create Decision Space ──
        with transaction.atomic():
            space = DecisionSpace.objects.create(
                brand=brand,
                vertical=brand.industry,
                target_market=target_market,
                specific_category=specific_category,
                version=1,
                is_active=True,
                metadata={
                    'auto_created': True,
                    'enrichment_timestamp': timezone.now().isoformat(),
                },
            )

            # ── Create Stages & Dimensions ──
            stages_config = self._generate_stages_and_dimensions(
                brand, specific_category, research
            )

            created_dimensions = []
            for stage_data in stages_config:
                stage = DecisionStage.objects.create(
                    decision_space=space,
                    name=stage_data['name'],
                    order=stage_data['order'],
                    description=stage_data.get('description', ''),
                )
                for dim_data in stage_data['dimensions']:
                    dim = DecisionDimension.objects.create(
                        stage=stage,
                        name=dim_data['name'],
                        weight=dim_data['weight'],
                        description=dim_data.get('description', ''),
                    )
                    created_dimensions.append(dim)

            # ── Persist Competitors ──
            self._persist_competitors(space, competitors)

        return {
            'id': space.id,
            'version': space.version,
            'status': 'created',
            'stages': len(stages_config),
            'dimensions': len(created_dimensions),
            'competitors_added': len(competitors),
        }

    def _persist_competitors(
        self,
        space,
        competitors: List[Dict[str, str]],
    ):
        """Persist discovered competitors to CompetitorContext."""
        from app.decisionspace.models import CompetitorContext
        for comp in competitors:
            CompetitorContext.objects.update_or_create(
                decision_space=space,
                name=comp['name'],
                defaults={
                    'competitor_type': comp.get('type', 'primary'),
                    'metadata': {
                        k: v for k, v in comp.items()
                        if k not in ('name', 'type')
                    },
                },
            )

    def _generate_prompt_strategy(
        self,
        brand: Brand,
        research: Dict[str, Any],
        competitors: List[Dict[str, str]],
        dimensions: list,
    ) -> Dict[str, Any]:
        """
        Use LLM to determine prompt type ratios and per-dimension budget
        based on brand context, category, and buyer behavior patterns.

        Returns a strategy dict like:
        {
            "total_prompts": 200,
            "prompts_per_dimension": 10,
            "ratios": {"generic": 0.40, "brand_aware": 0.30, "brand_specific": 0.30},
            "stage_overrides": {"Awareness": {"generic": 0.30, ...}, ...},
            "reasoning": "..."
        }
        """
        specific_category = brand.specific_category or brand.get_industry_display()
        target_market = brand.target_markets[0] if brand.target_markets else 'B2C'
        num_dimensions = len(dimensions)

        # Gather stage names for stage-level overrides
        stage_names = list({dim.stage.name for dim in dimensions})

        system = (
            "You are a brand measurement strategist. Given a brand's context, "
            "determine the optimal prompt generation strategy.\n\n"
            "Return ONLY valid JSON with these keys:\n"
            "- total_prompts: int (target total across all dimensions, typically 60-120)\n"
            "- prompts_per_dimension: int (average prompts per dimension, typically 4-8)\n"
            "- ratios: {generic: float, brand_aware: float, brand_specific: float} (must sum to ~1.0)\n"
            "- stage_overrides: {stage_name: {generic: float, brand_aware: float, brand_specific: float}} "
            "for stages where ratios differ from the default\n"
            "- reasoning: string explaining your choices\n"
        )

        brand_summary = research.get('brand_summary', '')
        market_position = research.get('market_position', '')
        buyer_concerns = research.get('buyer_concerns', [])
        products = research.get('products', brand.key_products or [])
        competitor_names = [c.get('name', '') for c in competitors[:8]]

        user = (
            f"Brand: {brand.name}\n"
            f"Category: {specific_category}\n"
            f"Market: {target_market}\n"
            f"Location: {brand.location_display}\n"
            f"Products: {', '.join(products[:6]) if products else 'N/A'}\n"
            f"Competitors: {', '.join(competitor_names) if competitor_names else 'few known'}\n"
            f"Market position: {market_position or 'unknown'}\n"
            f"Buyer concerns: {', '.join(buyer_concerns[:5]) if buyer_concerns else 'N/A'}\n"
            f"Brand summary: {brand_summary[:300] if brand_summary else 'N/A'}\n"
            f"Primary audience: {brand.primary_audience or 'general'}\n"
            f"Number of dimensions: {num_dimensions}\n"
            f"Buyer journey stages: {', '.join(stage_names)}\n\n"
            "Consider:\n"
            "- Brand awareness: well-known brands get more brand_specific, unknown brands get more generic\n"
            "- Category type: commodity categories (food, dairy) get more brand-name queries; "
            "high-consideration categories (SaaS, electronics) get more generic research queries\n"
            "- Purchase frequency: repeat-purchase categories mean buyers already know brands\n"
            "- Competitor density: crowded markets mean more comparative/brand_specific queries\n\n"
            "Determine the optimal prompt strategy."
        )

        try:
            raw = self._ai._chat(system, user, max_tokens=800, temperature=0.3)
            strategy = self._ai._safe_json(raw)
            if isinstance(strategy, dict) and 'ratios' in strategy:
                # Validate and cap
                ratios = strategy.get('ratios', {})
                for key in ['generic', 'brand_aware', 'brand_specific']:
                    if key not in ratios:
                        ratios[key] = 0.33
                # Normalize to sum to 1.0
                total_r = sum(ratios.values())
                if total_r > 0:
                    ratios = {k: round(v / total_r, 2) for k, v in ratios.items()}
                strategy['ratios'] = ratios

                # Cap total prompts
                tp = strategy.get('total_prompts', 80)
                strategy['total_prompts'] = max(40, min(int(tp), 300))

                ppd = strategy.get('prompts_per_dimension', 5)
                strategy['prompts_per_dimension'] = max(3, min(int(ppd), 15))

                return strategy
        except Exception as exc:
            logger.warning("Prompt strategy generation failed: %s — using defaults", exc)

        # Fallback: sensible defaults
        return {
            'total_prompts': min(num_dimensions * 10, 200),
            'prompts_per_dimension': 10,
            'ratios': {'generic': 0.40, 'brand_aware': 0.30, 'brand_specific': 0.30},
            'stage_overrides': {},
            'reasoning': 'Default strategy (LLM call failed or unavailable)',
        }

    def _generate_stages_and_dimensions(
        self,
        brand: Brand,
        specific_category: str,
        research: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Use AI to generate tailored stages and dimensions for this brand,
        or fall back to sensible defaults.
        """
        buyer_concerns = research.get('buyer_concerns', [])
        products = research.get('products', brand.key_products or [])

        try:
            system = (
                "You are a decision-intelligence architect. Given a brand's context, "
                "design 5 buyer-journey stages with 3-4 dimensions each.\n\n"
                "Return ONLY valid JSON:\n"
                "[\n"
                "  {\n"
                '    "name": "Stage Name",\n'
                '    "order": 1,\n'
                '    "description": "...",\n'
                '    "dimensions": [\n'
                '      {"name": "Dimension Name", "weight": 0.25, "description": "..."}\n'
                "    ]\n"
                "  }\n"
                "]\n\n"
                "Rules:\n"
                "- Stages: Awareness, Consideration, Comparison, Trust/Risk, Conversion\n"
                "- Dimensions should be specific to this brand's category\n"
                "- Weights within a stage must sum to ~1.0\n"
                "- 3-4 dimensions per stage\n"
            )

            user = (
                f"Brand: {brand.name}\n"
                f"Category: {specific_category}\n"
                f"Location: {brand.location_display}\n"
                f"Products: {', '.join(products[:5]) if products else 'N/A'}\n"
                f"Buyer concerns: {', '.join(buyer_concerns[:6]) if buyer_concerns else 'N/A'}\n"
                f"Target market: {brand.target_markets[0] if brand.target_markets else 'B2C'}\n"
                f"Primary audience: {brand.primary_audience or 'General consumers'}\n\n"
                f"Design the buyer-journey stages and dimensions."
            )

            raw = self._ai._chat(system, user, max_tokens=2000)
            stages = self._ai._safe_json(raw)

            if isinstance(stages, list) and len(stages) >= 3:
                # Validate and clean
                cleaned = []
                for s in stages:
                    if not isinstance(s, dict) or 'name' not in s:
                        continue
                    dims = s.get('dimensions', [])
                    if not isinstance(dims, list):
                        continue
                    cleaned_dims = []
                    for d in dims:
                        if isinstance(d, dict) and 'name' in d:
                            weight = d.get('weight', 0.25)
                            if isinstance(weight, (int, float)):
                                weight = min(max(weight, 0.05), 1.0)
                            else:
                                weight = 0.25
                            cleaned_dims.append({
                                'name': d['name'],
                                'weight': weight,
                                'description': d.get('description', ''),
                            })
                    if cleaned_dims:
                        cleaned.append({
                            'name': s['name'],
                            'order': s.get('order', len(cleaned) + 1),
                            'description': s.get('description', ''),
                            'dimensions': cleaned_dims,
                        })
                if len(cleaned) >= 3:
                    return cleaned

        except Exception as exc:
            logger.warning("AI stage generation failed: %s — using defaults", exc)

        # Fallback: default stages
        return self._default_stages(specific_category)

    @staticmethod
    def _default_stages(specific_category: str) -> List[Dict[str, Any]]:
        """Sensible default stages and dimensions."""
        return [
            {
                'name': 'Awareness',
                'order': 1,
                'description': 'How buyers first discover and learn about the category',
                'dimensions': [
                    {'name': 'Category awareness', 'weight': 0.35, 'description': f'Awareness of {specific_category} solutions'},
                    {'name': 'Brand visibility', 'weight': 0.35, 'description': 'How visible the brand is in search/recommendations'},
                    {'name': 'Information quality', 'weight': 0.30, 'description': 'Quality and accessibility of educational content'},
                ],
            },
            {
                'name': 'Consideration',
                'order': 2,
                'description': 'Active evaluation of options',
                'dimensions': [
                    {'name': 'Product capability', 'weight': 0.30, 'description': 'Core product features and capabilities'},
                    {'name': 'Ease of use', 'weight': 0.25, 'description': 'User-friendliness and learning curve'},
                    {'name': 'Pricing perception', 'weight': 0.25, 'description': 'Perceived value for money'},
                    {'name': 'Reviews and social proof', 'weight': 0.20, 'description': 'Peer opinions and third-party validation'},
                ],
            },
            {
                'name': 'Comparison',
                'order': 3,
                'description': 'Side-by-side evaluation against alternatives',
                'dimensions': [
                    {'name': 'Competitive positioning', 'weight': 0.30, 'description': 'How the brand stacks up against competitors'},
                    {'name': 'Feature differentiation', 'weight': 0.25, 'description': 'Unique features vs alternatives'},
                    {'name': 'Accuracy and reliability', 'weight': 0.25, 'description': 'Technical reliability and accuracy'},
                    {'name': 'Value comparison', 'weight': 0.20, 'description': 'Price-to-value ratio vs competitors'},
                ],
            },
            {
                'name': 'Trust / Risk',
                'order': 4,
                'description': 'Building confidence and addressing concerns',
                'dimensions': [
                    {'name': 'Safety and certification', 'weight': 0.30, 'description': 'Regulatory compliance and safety standards'},
                    {'name': 'Brand credibility', 'weight': 0.25, 'description': 'Trust signals, endorsements, credentials'},
                    {'name': 'Customer support', 'weight': 0.25, 'description': 'Post-purchase support and reliability'},
                    {'name': 'Risk mitigation', 'weight': 0.20, 'description': 'Return policies, warranties, guarantees'},
                ],
            },
            {
                'name': 'Conversion / Choice',
                'order': 5,
                'description': 'Final purchase decision',
                'dimensions': [
                    {'name': 'Purchase confidence', 'weight': 0.35, 'description': 'Overall confidence in choosing this brand'},
                    {'name': 'Recommendation likelihood', 'weight': 0.35, 'description': 'Whether AI recommends this brand'},
                    {'name': 'Buying friction', 'weight': 0.30, 'description': 'Ease of purchase process'},
                ],
            },
        ]

    def _generate_all_prompts(
        self,
        space,
        brand: Brand,
        research: Dict[str, Any],
        competitors: List[Dict[str, str]],
        dimensions: list,
    ) -> int:
        """
        Generate stratified prompts using the prompt strategy stored in
        space.metadata['prompt_strategy']. The strategy determines:
        - Total prompt budget (hard cap)
        - Per-dimension prompt count
        - Prompt type ratios (generic / brand_aware / brand_specific)
        - Optional per-stage ratio overrides

        One batch API call per (stage, prompt_type). Falls back to
        per-dimension generation if the batch call fails.
        """
        from app.decisionspace.models import DecisionPrompt
        from collections import defaultdict
        import math

        specific_category = brand.specific_category or brand.get_industry_display()
        target_market = brand.target_markets[0] if brand.target_markets else 'B2C'
        total_created = 0

        # ── Load strategy ──
        strategy = (space.metadata or {}).get('prompt_strategy', {})
        total_budget = strategy.get('total_prompts', 200)
        ppd = strategy.get('prompts_per_dimension', 10)
        default_ratios = strategy.get('ratios', {
            'generic': 0.40, 'brand_aware': 0.30, 'brand_specific': 0.30,
        })
        stage_overrides = strategy.get('stage_overrides', {})

        # ── Group dimensions by stage, ordered by stage.order ──
        stage_dims: Dict[str, List] = defaultdict(list)
        stage_order: Dict[str, int] = {}
        for dim in dimensions:
            stage_dims[dim.stage.name].append(dim)
            stage_order[dim.stage.name] = dim.stage.order

        # Sort stages by their order so budget is distributed evenly
        sorted_stages = sorted(stage_dims.keys(), key=lambda s: stage_order.get(s, 99))
        num_stages = len(sorted_stages)

        # Per-stage budget: distribute total evenly across stages
        per_stage_budget = total_budget // max(num_stages, 1)

        shared_kwargs = {
            'specific_category': specific_category,
            'brand_name': brand.name,
            'target_market': target_market,
            'brand_context': research,
            'competitors': competitors,
            'brand_location': brand.location_display,
            'primary_audience': brand.primary_audience or '',
            'pricing_tier': brand.pricing_tier or '',
        }

        prompt_metadata = {
            'generation_version': 'v6_simple_template',
            'had_brand_context': bool(research.get('brand_summary')),
            'competitor_count': len(competitors),
            'brand_location': brand.location_display,
        }

        for stage_name in sorted_stages:
            stage_dimension_list = stage_dims[stage_name]
            # Check total budget
            if total_created >= total_budget:
                logger.info("[%s] Hit total budget (%d) — stopping generation", brand.name, total_budget)
                break

            stage_created = 0

            # Get ratios for this stage (override or default)
            ratios = stage_overrides.get(stage_name, default_ratios)
            num_dims = len(stage_dimension_list)

            # Calculate how many prompts each type gets per dimension.
            # ppd is total prompts per dimension across all types.
            # canonical/exploratory/stress counts are passed to the batch
            # method for backward compat, but roles are classified post-hoc.
            prompt_type_allocations = []
            for pt, ratio in ratios.items():
                if ratio <= 0:
                    continue
                pt_per_dim = max(1, round(ppd * ratio))
                # Nominal split — actual roles determined post-hoc
                can_n = max(1, round(pt_per_dim * 0.55))
                exp_n = max(0, round(pt_per_dim * 0.30))
                str_n = max(0, pt_per_dim - can_n - exp_n)
                prompt_type_allocations.append((pt, can_n, exp_n, str_n))

            # Get stage description for the simple-template system prompt
            stage_desc = stage_dimension_list[0].stage.description if stage_dimension_list else ''

            dim_dicts = [
                {'name': dim.name, 'description': dim.description}
                for dim in stage_dimension_list
            ]
            dim_by_name = {dim.name: dim for dim in stage_dimension_list}

            logger.info(
                "[%s] Stage '%s': %d dims, budget %d, allocations %s",
                brand.name, stage_name, num_dims, per_stage_budget,
                [(pt, c, e, s) for pt, c, e, s in prompt_type_allocations],
            )

            for prompt_type, can_n, exp_n, str_n in prompt_type_allocations:
                if total_created >= total_budget or stage_created >= per_stage_budget:
                    break

                try:
                    batch_result = self._ai.generate_stratified_stage_batch(
                        stage_name=stage_name,
                        dimensions=dim_dicts,
                        prompt_type=prompt_type,
                        canonical_per_dim=can_n,
                        exploratory_per_dim=exp_n,
                        stress_per_dim=str_n,
                        stage_description=stage_desc,
                        **shared_kwargs,
                    )

                    for dim_name, roles_data in batch_result.items():
                        if total_created >= total_budget or stage_created >= per_stage_budget:
                            break
                        dim_obj = dim_by_name.get(dim_name)
                        if dim_obj is None:
                            continue
                        for role_key in ['canonical', 'exploratory', 'stress']:
                            for item in roles_data.get(role_key, []):
                                if total_created >= total_budget or stage_created >= per_stage_budget:
                                    break
                                DecisionPrompt.objects.create(
                                    dimension=dim_obj,
                                    text=item['text'],
                                    prompt_type=prompt_type,
                                    prompt_set_role=role_key,
                                    intent_type=item['intent_type'],
                                    confidence_score=item['confidence_score'],
                                    confidence_inputs=item['confidence_inputs'],
                                    source=item.get('source', 'ai_generated'),
                                    is_validated=False,
                                    metadata={
                                        **prompt_metadata,
                                        'batch_generated': True,
                                        **(item.get('metadata', {})),
                                    },
                                )
                                total_created += 1
                                stage_created += 1

                except Exception as batch_exc:
                    logger.warning(
                        "Batch failed for stage '%s' [%s]: %s — per-dimension fallback",
                        stage_name, prompt_type, batch_exc,
                    )
                    for dim in stage_dimension_list:
                        if total_created >= total_budget or stage_created >= per_stage_budget:
                            break
                        try:
                            stratified = self._ai.generate_stratified_prompts(
                                dimension_name=dim.name,
                                stage_name=stage_name,
                                specific_category=specific_category,
                                brand_name=brand.name,
                                prompt_type=prompt_type,
                                target_market=target_market,
                                brand_context=research,
                                competitors=competitors,
                                dimension_description=dim.description,
                                brand_location=brand.location_display,
                                primary_audience=brand.primary_audience or '',
                                pricing_tier=brand.pricing_tier or '',
                                canonical_count=can_n,
                                exploratory_count=exp_n,
                                stress_count=str_n,
                            )
                            for role_key in ['canonical', 'exploratory', 'stress']:
                                for item in stratified.get(role_key, []):
                                    if total_created >= total_budget or stage_created >= per_stage_budget:
                                        break
                                    DecisionPrompt.objects.create(
                                        dimension=dim,
                                        text=item['text'],
                                        prompt_type=prompt_type,
                                        prompt_set_role=role_key,
                                        intent_type=item['intent_type'],
                                        confidence_score=item['confidence_score'],
                                        confidence_inputs=item['confidence_inputs'],
                                        source='ai_generated',
                                        is_validated=False,
                                        metadata={**prompt_metadata, 'batch_fallback': True},
                                    )
                                    total_created += 1
                                    stage_created += 1
                        except Exception as dim_exc:
                            logger.warning(
                                "Per-dimension fallback failed for %s/%s [%s]: %s",
                                stage_name, dim.name, prompt_type, dim_exc,
                            )

        logger.info("[%s] Generated %d prompts (budget: %d)", brand.name, total_created, total_budget)
        return total_created

