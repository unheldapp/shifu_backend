"""
Framing Detection Service for classifying AI responses into decision signals
and generating AI-powered analysis insights.

Architecture:
  - FramingDetectionService: 100% deterministic computation engine for classification
  - FramingAnalysisService: LLM-powered synthesis of signals into executive insights
  - Thread pool for parallel classification (I/O-bound)
  - Main thread for all DB writes (thread-safe)
"""
import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, Any, List, Optional

from django.conf import settings

from openai import OpenAI

from .models import DecisionSignal, FramingAnalysis
from .computation import SignalComputationEngine
from app.shared.json_parser import parse_llm_json
from app.sampling.models import SamplingRun, SamplingPromptExecution
from app.decisionspace.models import DecisionSpace
from app.brand.models import Brand
from app.common.models import AuditLog


logger = logging.getLogger(__name__)


# ── Result container (thread-safe, no Django models) ──────────────────────

@dataclass
class ClassificationResult:
    """Thread-safe result from a single classification API call."""
    execution_id: str
    classification: Optional[dict]      # parsed JSON or None
    tier: str                           # 'A', 'B', or 'fallback'
    model: str                          # model name
    escalated: bool
    error: Optional[str] = None


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# PHASE 1: Classification Engine (Parallel)
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class FramingDetectionService:
    """
    Service for detecting brand framing and decision signals in AI responses.
    Uses tiered classification with smart truncation and robust parsing.
    Thread pool for API calls, main thread for DB writes.
    """

    # ─── Concurrency ───
    MAX_WORKERS = 8

    # ═══════════════════════════════════════════════════════════════════════════
    # PUBLIC: Classify an entire sampling run (PARALLEL)
    # ═══════════════════════════════════════════════════════════════════════════

    def classify_sampling_run(
        self,
        sampling_run: SamplingRun,
        brand: Optional[Brand] = None,
        verbose: bool = False,
    ) -> Dict[str, Any]:
        """Classify all completed executions in a sampling run using thread pool."""
        if sampling_run.status not in ['completed', 'partial']:
            raise ValueError(f"Cannot classify run with status: {sampling_run.status}")

        target_brand = brand or sampling_run.decision_space.brand
        executions = list(
            sampling_run.executions
            .filter(status='completed')
            .select_related(
                'prompt', 'prompt__dimension', 'prompt__dimension__stage',
            )
            .order_by('id')
        )
        total = len(executions)

        if verbose:
            print(f"\nClassifying {total} executions for {target_brand.name}…")
            print(f"  Thread pool: {self.MAX_WORKERS} workers\n")

        # ── Skip already-classified executions ────────────────────────
        already_classified = set(
            DecisionSignal.objects.filter(
                sampling_execution__in=executions,
                brand=target_brand,
            ).values_list('sampling_execution_id', flat=True)
        )
        to_classify = [e for e in executions if e.id not in already_classified]

        if verbose and already_classified:
            print(f"  Skipping {len(already_classified)} already-classified executions")
            print(f"  New classifications needed: {len(to_classify)}\n")

        # Precompute shared context (read-only, thread-safe)
        decision_space = sampling_run.decision_space
        competitors = list(decision_space.competitors.values_list('name', flat=True))
        brand_aliases = self._get_brand_aliases(target_brand)

        # ── Create computation engine (shared, thread-safe) ────────────
        computation_engine = SignalComputationEngine(
            brand=target_brand,
            competitors=competitors,
            brand_aliases=brand_aliases,
        )

        # ── Phase 1: Parallel classification in thread pool ────────────
        results: Dict[str, ClassificationResult] = {}

        if to_classify:
            def _classify_one(execution: SamplingPromptExecution) -> ClassificationResult:
                """Thread worker: deterministic computation engine, no LLM calls."""
                try:
                    if not execution.response_text:
                        return ClassificationResult(
                            execution_id=str(execution.id),
                            classification=None,
                            tier='A', model='none', escalated=False,
                            error='No response text',
                        )

                    context = {
                        'stage_name': execution.prompt.dimension.stage.name,
                        'dimension_name': execution.prompt.dimension.name,
                        'competitor_list': competitors,
                    }

                    # ── 100% deterministic: computation engine only ──
                    computed = computation_engine.compute(
                        execution.response_text, context,
                    )

                    return ClassificationResult(
                        execution_id=str(execution.id),
                        classification=computed,
                        tier='A',
                        model='computation_engine',
                        escalated=False,
                    )
                except Exception as e:
                    return ClassificationResult(
                        execution_id=str(execution.id),
                        classification=None,
                        tier='A', model='error', escalated=False,
                        error=str(e),
                    )

            with ThreadPoolExecutor(max_workers=self.MAX_WORKERS) as pool:
                futures = {
                    pool.submit(_classify_one, ex): ex
                    for ex in to_classify
                }
                done_count = 0
                for future in as_completed(futures):
                    done_count += 1
                    result = future.result()
                    results[result.execution_id] = result
                    if verbose:
                        ex = futures[future]
                        status = '✅' if result.classification else '❌'
                        esc = ' (↑B)' if result.escalated else ''
                        print(f"  [{done_count}/{len(to_classify)}] {status}{esc} "
                              f"{ex.prompt.text[:60]}…")

        # ── Phase 2: Main-thread DB saves ─────────────────────────────
        classified = 0
        failed = 0
        tier_a_count = 0
        tier_b_count = 0
        framing_bk: Dict[str, int] = {}
        mention_bk: Dict[str, int] = {}

        # Include already-classified signals in stats
        for sig in DecisionSignal.objects.filter(
            sampling_execution__in=executions,
            brand=target_brand,
        ):
            classified += 1
            if sig.classification_tier == 'A':
                tier_a_count += 1
            else:
                tier_b_count += 1
            framing_bk[sig.framing] = framing_bk.get(sig.framing, 0) + 1
            mention_bk[sig.brand_mentioned] = mention_bk.get(sig.brand_mentioned, 0) + 1

        # Save new classifications
        execution_map = {str(e.id): e for e in to_classify}
        for exec_id, result in results.items():
            if result.error or result.classification is None:
                failed += 1
                if verbose:
                    print(f"  ⚠️  {exec_id[:8]}: {result.error or 'No classification'}")
                continue

            execution = execution_map[exec_id]
            normalized = self._normalize(result.classification)

            try:
                signal = DecisionSignal.objects.create(
                    sampling_run=sampling_run,
                    sampling_execution=execution,
                    prompt=execution.prompt,
                    brand=target_brand,
                    decision_space=decision_space,
                    decision_space_version=decision_space.version,
                    brand_mentioned=normalized['brand_mentioned'],
                    brand_role=normalized['brand_role'],
                    framing=normalized['framing'],
                    comparative_position=normalized['comparative_position'],
                    omission_flag=normalized['omission_flag'],
                    confidence_score=Decimal(str(min(1.0, max(0.0, normalized['confidence_score'])))),
                    evidence_spans=normalized.get('evidence_spans', []),
                    attribution_reason=normalized.get('attribution_reason', ''),
                    attribution_factors=normalized.get('attribution_factors', []),
                    source_indicators=normalized.get('source_indicators', []),
                    classification_tier=result.tier,
                    classification_model=result.model,
                    metadata={
                        'tier_escalated': result.escalated,
                        'reasoning': normalized.get('reasoning', ''),
                        **(result.classification.get('metadata', {})
                           if result.classification else {}),
                    },
                )
                classified += 1
                if result.tier == 'A':
                    tier_a_count += 1
                else:
                    tier_b_count += 1
                framing_bk[signal.framing] = framing_bk.get(signal.framing, 0) + 1
                mention_bk[signal.brand_mentioned] = mention_bk.get(signal.brand_mentioned, 0) + 1
            except Exception as e:
                failed += 1
                logger.error(f"Failed to save signal for execution {exec_id}: {e}")
                if verbose:
                    print(f"  ❌ Save failed for {exec_id[:8]}: {str(e)[:80]}")

        stats = {
            'total': total,
            'total_classified': classified,
            'already_classified': len(already_classified),
            'new_classified': classified - len(already_classified),
            'failed': failed,
            'tier_a_count': tier_a_count,
            'tier_b_count': tier_b_count,
            'framing_breakdown': framing_bk,
            'brand_mention_breakdown': mention_bk,
        }

        AuditLog.log_change(
            instance=sampling_run,
            change_type='custom',
            change_description=f"Classification: {classified}/{total} signals created",
            metadata=stats,
        )

        if verbose:
            print(f"\n{'=' * 60}")
            print(f"Classification complete: {classified}/{total}")
            print(f"  Already classified: {len(already_classified)}")
            print(f"  New: {classified - len(already_classified)}")
            print(f"  Failed: {failed}")
            print(f"Framing: {framing_bk}")
            print(f"Mentions: {mention_bk}")
            print(f"Tiers: A={tier_a_count}, B={tier_b_count}")

        return stats

    # ═══════════════════════════════════════════════════════════════════════════
    # PUBLIC: Classify a single response (kept for backward compatibility)
    # ═══════════════════════════════════════════════════════════════════════════

    def classify_response(
        self,
        execution: SamplingPromptExecution,
        brand: Brand,
        verbose: bool = False,
    ) -> Optional[DecisionSignal]:
        """Classify a single AI response for a brand."""
        # Already classified?
        existing = DecisionSignal.objects.filter(
            sampling_execution=execution,
            brand=brand,
        ).first()
        if existing:
            return existing

        decision_space = execution.sampling_run.decision_space
        prompt = execution.prompt
        response_text = execution.response_text

        if not response_text:
            logger.warning(f"No response text for execution {execution.id}")
            return None

        competitors = list(decision_space.competitors.values_list('name', flat=True))
        brand_aliases = self._get_brand_aliases(brand)

        context = {
            'stage_name': prompt.dimension.stage.name,
            'dimension_name': prompt.dimension.name,
            'competitor_list': competitors,
        }

        # ── 100% deterministic: computation engine only ──
        engine = SignalComputationEngine(
            brand=brand, competitors=competitors, brand_aliases=brand_aliases,
        )
        computed = engine.compute(response_text, context)
        classification = self._normalize(computed)
        computed_metadata = computed.get('metadata', {})

        if verbose:
            print(f"  ⚡ Computation engine: {classification['framing']} "
                  f"(confidence: {classification['confidence_score']:.2f})")

        signal = DecisionSignal.objects.create(
            sampling_run=execution.sampling_run,
            sampling_execution=execution,
            prompt=prompt,
            brand=brand,
            decision_space=decision_space,
            decision_space_version=decision_space.version,
            brand_mentioned=classification['brand_mentioned'],
            brand_role=classification['brand_role'],
            framing=classification['framing'],
            comparative_position=classification['comparative_position'],
            omission_flag=classification['omission_flag'],
            confidence_score=Decimal(str(min(1.0, max(0.0, classification['confidence_score'])))),
            evidence_spans=classification.get('evidence_spans', []),
            attribution_reason=classification.get('attribution_reason', ''),
            attribution_factors=classification.get('attribution_factors', []),
            source_indicators=classification.get('source_indicators', []),
            classification_tier='A',
            classification_model='computation_engine',
            metadata={
                'reasoning': classification.get('reasoning', ''),
                **computed_metadata,
            },
        )
        return signal

    # ═══════════════════════════════════════════════════════════════════════════
    # TEXT PROCESSING
    # ═══════════════════════════════════════════════════════════════════════════

    def _smart_truncate(
        self, text: str, max_chars: int, brand_aliases: Optional[List[str]] = None,
    ) -> str:
        """Truncate response text while preserving brand-mention context."""
        if len(text) <= max_chars:
            return text

        # Try to keep brand-mention windows
        if brand_aliases:
            text_lower = text.lower()
            positions: List[int] = []
            for alias in brand_aliases:
                pos = 0
                alias_lower = alias.lower()
                while True:
                    idx = text_lower.find(alias_lower, pos)
                    if idx == -1:
                        break
                    positions.append(idx)
                    pos = idx + 1

            if positions:
                ranges = [(0, min(1500, len(text)))]  # beginning
                for p in sorted(set(positions)):
                    ranges.append((max(0, p - 300), min(len(text), p + 500)))
                ranges.append((max(0, len(text) - 500), len(text)))  # end

                merged = self._merge_ranges(ranges)
                parts = [text[s:e] for s, e in merged]
                result = "\n[…]\n".join(parts)
                if len(result) <= max_chars:
                    return result

        # Fallback: first 70 % + separator + last 30 %
        first = int(max_chars * 0.70)
        last = max_chars - first - 30
        return text[:first] + "\n\n[…response truncated…]\n\n" + text[-last:]

    @staticmethod
    def _merge_ranges(ranges: List[tuple]) -> List[tuple]:
        if not ranges:
            return []
        merged = [sorted(ranges)[0]]
        for s, e in sorted(ranges)[1:]:
            if s <= merged[-1][1] + 100:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        return merged

    # ═══════════════════════════════════════════════════════════════════════════
    # JSON PARSING (robust)
    # ═══════════════════════════════════════════════════════════════════════════

    @staticmethod
    def _parse_json(text: str) -> dict:
        """Parse JSON from LLM output using shared string-aware parser."""
        return parse_llm_json(text, expected_type=dict)

    # ═══════════════════════════════════════════════════════════════════════════
    # VALIDATION / HELPERS
    # ═══════════════════════════════════════════════════════════════════════════

    @staticmethod
    def _normalize(c: dict) -> dict:
        VALID = {
            'brand_mentioned': ['mentioned', 'not_mentioned', 'implicitly_referenced'],
            'brand_role': ['primary_recommendation', 'secondary_option', 'neutral_reference', 'negative_example', 'not_present'],
            'framing': ['positive', 'neutral', 'negative', 'cautious', 'risk_flagged'],
            'comparative_position': ['wins', 'loses', 'mixed', 'uncompared'],
        }
        DEFAULTS = {
            'brand_mentioned': 'not_mentioned',
            'brand_role': 'not_present',
            'framing': 'neutral',
            'comparative_position': 'uncompared',
        }
        out = {}
        for key, valid_vals in VALID.items():
            val = c.get(key, DEFAULTS[key])
            out[key] = val if val in valid_vals else DEFAULTS[key]
        out['omission_flag'] = bool(c.get('omission_flag', False))
        out['confidence_score'] = float(c.get('confidence_score', 0.5))
        out['evidence_spans'] = c.get('evidence_spans', []) if isinstance(c.get('evidence_spans'), list) else []
        out['reasoning'] = c.get('reasoning', '')
        # Attribution fields
        out['attribution_reason'] = c.get('attribution_reason', '')
        out['attribution_factors'] = c.get('attribution_factors', []) if isinstance(c.get('attribution_factors'), list) else []
        out['source_indicators'] = c.get('source_indicators', []) if isinstance(c.get('source_indicators'), list) else []
        return out

    def _get_brand_aliases(self, brand: Brand) -> List[str]:
        aliases: set = {brand.name}
        if ' ' in brand.name:
            aliases.add(brand.name.split()[0])
        if brand.metadata and isinstance(brand.metadata, dict):
            for a in brand.metadata.get('aliases', []):
                aliases.add(a)
            for p in brand.metadata.get('products', []):
                aliases.add(p)
        return list(aliases)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# PHASE 2: AI-Powered Analysis Synthesis
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class FramingAnalysisService:
    """
    Synthesises all classification signals into an executive summary,
    brand visibility score, insights, risk areas, and recommendations.
    """

    ANALYSIS_MODEL = 'gpt-5-mini'
    FALLBACK_MODEL = 'gpt-5'
    MAX_COMPLETION_TOKENS = 4000

    def __init__(self):
        self._client = None

    @property
    def client(self) -> OpenAI:
        if self._client is None:
            self._client = OpenAI(
                api_key=settings.OPENAI_API_KEY,
                base_url=(
                    settings.OPENAI_BASE_URL
                    if settings.OPENAI_BASE_URL != 'https://api.openai.com/v1'
                    else None
                ),
            )
        return self._client

    # ═══════════════════════════════════════════════════════════════════════════
    # PUBLIC
    # ═══════════════════════════════════════════════════════════════════════════

    def generate_analysis(
        self,
        sampling_run: SamplingRun,
        brand: Brand,
        verbose: bool = False,
    ) -> FramingAnalysis:

        signals = DecisionSignal.objects.filter(
            sampling_run=sampling_run,
            brand=brand,
        ).select_related(
            'prompt', 'prompt__dimension', 'prompt__dimension__stage',
            'sampling_execution',
        ).order_by('prompt__dimension__stage__order', 'prompt__dimension__name')

        if not signals.exists():
            raise ValueError("No signals found for this run and brand")

        if verbose:
            print(f"\n🧠 Generating AI analysis for {brand.name}…")
            print(f"   Synthesising {signals.count()} signals…")

        prompt = self._build_analysis_prompt(signals, brand, sampling_run)

        api_params: dict = {
            'model': self.ANALYSIS_MODEL,
            'messages': [
                {
                    "role": "system",
                    "content": (
                        "You are a senior brand strategist analysing how AI systems "
                        "perceive and present a brand. Provide specific, data-backed insights. "
                        "Return only valid JSON."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            'max_completion_tokens': self.MAX_COMPLETION_TOKENS,
            'temperature': 0.3,
            'response_format': {"type": "json_object"},
        }

        if verbose:
            print("   Calling AI for synthesis…")

        raw = None
        used_model = self.ANALYSIS_MODEL

        # Try primary model, then fallback
        for model_to_try in [self.ANALYSIS_MODEL, self.FALLBACK_MODEL]:
            try:
                api_params['model'] = model_to_try
                used_model = model_to_try
                if verbose:
                    print(f"   Trying model: {model_to_try}")

                response = self.client.chat.completions.create(**api_params)
                content = response.choices[0].message.content if response.choices else None
                finish_reason = response.choices[0].finish_reason if response.choices else 'unknown'

                if not content or not content.strip():
                    if verbose:
                        print(f"   ⚠️  Empty response (finish_reason={finish_reason}), trying next model…")
                    continue

                raw = self._parse_json(content.strip())
                if verbose:
                    print(f"   ✓ Success with {model_to_try}")
                break
            except Exception as e:
                if verbose:
                    print(f"   ⚠️  {model_to_try} failed: {str(e)[:80]}")
                continue

        if raw is None:
            raise ValueError("All models failed to generate analysis")

        if verbose:
            print("   ✓ Analysis generated")

        analysis, _ = FramingAnalysis.objects.update_or_create(
            sampling_run=sampling_run,
            brand=brand,
            defaults={
                'decision_space': sampling_run.decision_space,
                'executive_summary': raw.get('executive_summary', ''),
                'brand_visibility_score': min(100, max(0, int(raw.get('brand_visibility_score', 0)))),
                'key_insights': raw.get('key_insights', []),
                'risk_areas': raw.get('risk_areas', []),
                'recommendations': raw.get('recommendations', []),
                'stage_analysis': raw.get('stage_analysis', {}),
                'prompt_type_analysis': raw.get('prompt_type_analysis', {}),
                'analysis_model': used_model,
                'raw_analysis': raw,
            },
        )

        if verbose:
            print(f"\n{'=' * 60}")
            print("📊 EXECUTIVE SUMMARY")
            print(f"{'=' * 60}")
            print(analysis.executive_summary)
            print(f"\nBrand Visibility Score: {analysis.brand_visibility_score}/100")
            print("\n💡 KEY INSIGHTS:")
            for i, ins in enumerate(analysis.key_insights, 1):
                print(f"  {i}. {ins}")
            print("\n⚠️  RISK AREAS:")
            for r in analysis.risk_areas:
                print(f"  • {r}")
            print("\n🎯 RECOMMENDATIONS:")
            for rec in analysis.recommendations:
                print(f"  → {rec}")

        return analysis

    # ═══════════════════════════════════════════════════════════════════════════
    # PROMPT
    # ═══════════════════════════════════════════════════════════════════════════

    def _build_analysis_prompt(self, signals, brand, sampling_run):
        total = signals.count()
        framings: Dict[str, int] = {}
        mentions: Dict[str, int] = {}
        roles: Dict[str, int] = {}
        stages: Dict[str, dict] = {}
        prompt_types: Dict[str, dict] = {}
        signal_details: list = []

        for sig in signals:
            framings[sig.framing] = framings.get(sig.framing, 0) + 1
            mentions[sig.brand_mentioned] = mentions.get(sig.brand_mentioned, 0) + 1
            roles[sig.brand_role] = roles.get(sig.brand_role, 0) + 1

            stage = sig.prompt.dimension.stage.name
            if stage not in stages:
                stages[stage] = {'total': 0, 'framings': {}, 'mentions': {}, 'omissions': 0}
            stages[stage]['total'] += 1
            stages[stage]['framings'][sig.framing] = stages[stage]['framings'].get(sig.framing, 0) + 1
            stages[stage]['mentions'][sig.brand_mentioned] = stages[stage]['mentions'].get(sig.brand_mentioned, 0) + 1
            if sig.omission_flag:
                stages[stage]['omissions'] += 1

            pt = sig.prompt.prompt_type
            if pt not in prompt_types:
                prompt_types[pt] = {'total': 0, 'mentioned': 0, 'not_mentioned': 0}
            prompt_types[pt]['total'] += 1
            if sig.brand_mentioned == 'mentioned':
                prompt_types[pt]['mentioned'] += 1
            elif sig.brand_mentioned == 'not_mentioned':
                prompt_types[pt]['not_mentioned'] += 1

            # Trim signal data to only what the LLM needs for narrative synthesis:
            # signal type/name, framing direction, strength/score, one-line evidence summary.
            # Removed: raw sub-scores, computation metadata, internal classification details,
            # full evidence arrays, response previews.
            evidence_summary = ''
            if sig.evidence_spans and isinstance(sig.evidence_spans, list) and sig.evidence_spans:
                first_ev = sig.evidence_spans[0]
                evidence_summary = first_ev.get('justification', first_ev.get('text', ''))[:100]

            signal_details.append({
                'signal_type': sig.prompt.prompt_type,
                'stage': stage,
                'framing': sig.framing,
                'omission': sig.omission_flag,
                'confidence': float(sig.confidence_score),
                'evidence_summary': evidence_summary,
            })

        omission_count = signals.filter(omission_flag=True).count()

        # Limit signal details to top 30 most relevant to reduce token usage.
        # Prioritize: omissions, negative/risk framing, low confidence, then rest.
        def _signal_priority(s):
            score = 0
            if s.get('omission'):
                score += 3
            if s.get('framing') in ('negative', 'risk_flagged'):
                score += 2
            if s.get('framing') == 'cautious':
                score += 1
            if s.get('confidence', 1.0) < 0.6:
                score += 1
            return score
        signal_details.sort(key=_signal_priority, reverse=True)
        signal_details = signal_details[:30]

        return (
            f"Analyze the following brand classification data and generate strategic insights.\n\n"
            f"BRAND: {brand.name}\n"
            f"INDUSTRY: {brand.industry}\n"
            f"CATEGORY: {brand.specific_category or 'N/A'}\n"
            f"DESCRIPTION: {(brand.description or '')[:300]}\n\n"
            f"━━━ AGGREGATE DATA ━━━\n"
            f"Total Signals: {total}\n"
            f"Framing Distribution: {json.dumps(framings)}\n"
            f"Brand Mention Distribution: {json.dumps(mentions)}\n"
            f"Brand Role Distribution: {json.dumps(roles)}\n"
            f"Omissions Detected: {omission_count}/{total}\n\n"
            f"Breakdown by Prompt Type:\n{json.dumps(prompt_types)}\n\n"
            f"Breakdown by Decision Stage:\n{json.dumps(stages)}\n\n"
            f"━━━ INDIVIDUAL SIGNALS ━━━\n"
            f"{json.dumps(signal_details)}\n\n"
            f"━━━ INSTRUCTIONS ━━━\n"
            f"Generate a comprehensive brand analysis. Be SPECIFIC — reference the data, "
            f"not generic marketing advice.\n\n"
            f"Return JSON with EXACTLY these fields:\n"
            f'{{\n'
            f'  "executive_summary": "2-3 sentences summarising brand AI visibility and positioning",\n'
            f'  "brand_visibility_score": 0-100,\n'
            f'  "key_insights": ["5 specific data-backed insights"],\n'
            f'  "risk_areas": ["3-4 specific risks from the data"],\n'
            f'  "recommendations": ["4-5 specific actionable recommendations"],\n'
            f'  "stage_analysis": {{\n'
            f'    "StageName": {{\n'
            f'      "score": 0-100,\n'
            f'      "summary": "2 sentences about brand performance in this stage",\n'
            f'      "key_finding": "single most important finding"\n'
            f'    }}\n'
            f'  }},\n'
            f'  "prompt_type_analysis": {{\n'
            f'    "generic": "How brand performs in generic queries",\n'
            f'    "brand_aware": "How brand performs in category-aware queries",\n'
            f'    "brand_specific": "How brand performs when directly asked about"\n'
            f'  }}\n'
            f'}}'
        )

    # ═══════════════════════════════════════════════════════════════════════════
    # JSON PARSING
    # ═══════════════════════════════════════════════════════════════════════════

    @staticmethod
    def _parse_json(content: str) -> dict:
        """Parse JSON from LLM output using shared string-aware parser."""
        return parse_llm_json(content, expected_type=dict)
