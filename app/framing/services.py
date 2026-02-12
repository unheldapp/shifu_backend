"""
Framing Detection Service for classifying AI responses into decision signals
and generating AI-powered analysis insights.

Optimised architecture:
  - Reuses a single OpenAI client (not one per classification)
  - Thread pool for parallel API calls (I/O-bound)
  - Main thread for all DB writes (thread-safe)
  - Tiered classification with smart escalation
"""
import json
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from decimal import Decimal
from typing import Dict, Any, List, Optional, Tuple

from django.conf import settings
from django.db import close_old_connections
from django.utils import timezone

from openai import OpenAI

from .models import DecisionSignal, FramingAnalysis
from .computation import SignalComputationEngine
from app.sampling.models import SamplingRun, SamplingPromptExecution
from app.decisionspace.models import DecisionPrompt, DecisionSpace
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

    # ─── Model Tiering: DIFFERENT models for each tier ───
    TIER_A_MODEL = 'gpt-5-mini'    # Fast, cheap classification
    TIER_B_MODEL = 'gpt-5'          # Best reasoning, used on escalation

    # ─── Token limits ───
    TIER_A_MAX_TOKENS = 2000
    TIER_B_MAX_TOKENS = 4000

    # ─── Response truncation ───
    MAX_RESPONSE_CHARS = 3000

    # ─── Classification thresholds ───
    CONFIDENCE_THRESHOLD = Decimal('0.55')
    COMPUTATION_CONFIDENCE_THRESHOLD = 0.65  # above this → skip LLM

    # ─── Pricing ───
    MODEL_PRICING = {
        'gpt-5-mini': {
            'prompt_cost_per_1m': Decimal('0.15'),
            'completion_cost_per_1m': Decimal('0.60'),
        },
        'gpt-5': {
            'prompt_cost_per_1m': Decimal('2.50'),
            'completion_cost_per_1m': Decimal('10.00'),
        },
    }

    SYSTEM_PROMPT = (
        "You are an expert brand analyst and classification system.\n\n"
        "YOUR TASK: Analyze an AI-generated response and classify how a specific brand is treated.\n\n"
        "CRITICAL RULES:\n"
        "1. FIRST, carefully search the ENTIRE response text for the brand name and all its aliases (case-insensitive).\n"
        "2. If the brand name or any alias appears ANYWHERE in the text, brand_mentioned MUST be \"mentioned\".\n"
        "3. If the brand is clearly described/referenced without being named, use \"implicitly_referenced\".\n"
        "4. Only use \"not_mentioned\" if the brand truly does NOT appear anywhere in the text.\n"
        "5. Base ALL classifications on evidence from the text — provide exact quotes.\n"
        "6. Return ONLY valid JSON, no explanation outside the JSON."
    )

    def __init__(self):
        self._client = None

    @property
    def client(self) -> OpenAI:
        """Lazy-initialised, reused OpenAI client."""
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
    # PROMPT BUILDING
    # ═══════════════════════════════════════════════════════════════════════════

    def _build_task_prompt(self, response_text: str, brand: Brand, context: dict) -> str:
        aliases = self._get_brand_aliases(brand)
        truncated = self._smart_truncate(response_text, self.MAX_RESPONSE_CHARS, aliases)

        return (
            f'Analyze how the brand "{brand.name}" is treated in the AI response below.\n\n'
            f'BRAND TO FIND: "{brand.name}"\n'
            f'ALL ALIASES TO SEARCH FOR (case-insensitive): {json.dumps(aliases)}\n'
            f'INDUSTRY: {brand.industry or "N/A"}\n'
            f'CATEGORY: {brand.specific_category or "N/A"}\n\n'
            f'DECISION CONTEXT:\n'
            f'- Decision Stage: {context["stage_name"]}\n'
            f'- Decision Dimension: {context["dimension_name"]}\n'
            f'- Known Competitors: {", ".join(context.get("competitor_list", [])) or "None specified"}\n\n'
            f'━━━ AI RESPONSE TO CLASSIFY ━━━\n'
            f'{truncated}\n'
            f'━━━ END OF RESPONSE ━━━\n\n'
            f'INSTRUCTIONS:\n'
            f'1. Search the entire text for "{brand.name}" and each alias (case-insensitive)\n'
            f'2. If found anywhere → brand_mentioned = "mentioned", then classify role and framing\n'
            f'3. If described but not named → brand_mentioned = "implicitly_referenced"\n'
            f'4. If truly absent → brand_mentioned = "not_mentioned", then check for omission\n\n'
            f'FIELD DEFINITIONS:\n'
            f'• brand_mentioned: "mentioned" | "not_mentioned" | "implicitly_referenced"\n'
            f'• brand_role: "primary_recommendation" | "secondary_option" | "neutral_reference" | "negative_example" | "not_present"\n'
            f'• framing — BE STRICT, DO NOT DEFAULT TO NEUTRAL:\n'
            f'  - "positive": Brand is recommended, praised, described favorably, or positioned as a leader/top option\n'
            f'  - "neutral": ONLY if brand is mentioned in purely factual/passing way with zero sentiment, OR topic is entirely unrelated to brand\'s category\n'
            f'  - "negative": Brand is criticized, compared unfavorably, OR brand is ABSENT while competitors in the same space ARE mentioned (omission = negative)\n'
            f'  - "cautious": Brand is mentioned with caveats/limitations, OR brand is absent from a response about its own category (visibility gap)\n'
            f'  - "risk_flagged": Safety, trust, compliance, or data concerns raised about the brand\n'
            f'  IMPORTANT: If the response discusses {brand.specific_category or brand.industry} and competitors appear but this brand does NOT, framing MUST be "negative" not "neutral"\n'
            f'  IMPORTANT: If the response discusses {brand.specific_category or brand.industry} with no brands at all and the brand is absent, framing should be "cautious" not "neutral"\n'
            f'• comparative_position: "wins" | "loses" | "mixed" | "uncompared"\n'
            f'• omission_flag: true if brand SHOULD appear (relevant topic + competitors present) but DOESN\'T\n'
            f'• confidence_score: 0.0 to 1.0\n'
            f'• evidence_spans: [{{"text": "exact quote from response", "justification": "why this matters"}}]\n'
            f'• reasoning: one-sentence explanation of your classification\n'
            f'• attribution_reason: 1-2 sentences explaining WHY the AI response treats the brand this way. '
            f'What content signals, data patterns, or knowledge gaps likely caused this specific treatment?\n'
            f'• attribution_factors: [{{"factor":"authority_signals|web_presence|content_recency|third_party_validation|'
            f'competitive_content|structured_data|brand_familiarity|category_association",'
            f'"description":"specific explanation","weight":"high|medium|low"}}]\n'
            f'• source_indicators: [{{"type":"official_website|reviews|news|research|social_media|forums|comparisons|regulatory",'
            f'"likely_present":true/false,"signal":"what this means for brand treatment"}}]\n\n'
            f'Return ONLY valid JSON:\n'
            f'{{"brand_mentioned":"...","brand_role":"...","framing":"...","comparative_position":"...","omission_flag":false,'
            f'"confidence_score":0.85,"evidence_spans":[{{"text":"...","justification":"..."}}],"reasoning":"...",'
            f'"attribution_reason":"...","attribution_factors":[{{"factor":"...","description":"...","weight":"..."}}],'
            f'"source_indicators":[{{"type":"...","likely_present":true,"signal":"..."}}]}}'
        )

    def _build_enhanced_task_prompt(
        self, response_text: str, brand: Brand, context: dict, computed: dict,
    ) -> str:
        """Build LLM prompt with pre-computed metrics for ambiguous cases only.
        The LLM interprets structured data instead of extracting from raw text."""
        aliases = self._get_brand_aliases(brand)
        # Keep a shorter excerpt — LLM doesn't need the full text since we pre-extracted
        truncated = self._smart_truncate(response_text, 1500, aliases)
        meta = computed.get('metadata', {})
        cm = meta.get('computed_metrics', {})
        es = meta.get('extraction_summary', {})

        return (
            f'You are resolving an AMBIGUOUS classification for brand "{brand.name}".\n\n'
            f'Our computation engine already extracted these facts from the AI response:\n'
            f'━━━ PRE-COMPUTED DATA ━━━\n'
            f'Brand mentions: {es.get("mention_count", 0)}\n'
            f'Share of voice: {es.get("share_of_voice", 0):.1f}%\n'
            f'Competitor mentions: {es.get("competitor_mention_count", 0)}\n'
            f'Positive sentiment words: {es.get("pos_word_count", 0)}\n'
            f'Negative sentiment words: {es.get("neg_word_count", 0)}\n'
            f'In recommendation section: {es.get("in_recommendation_section", False)}\n'
            f'List position: {es.get("list_position", "N/A")}\n'
            f'Structure type: {es.get("structure_type", "prose")}\n'
            f'Visibility score: {cm.get("visibility_score", 0):.3f}\n'
            f'Sentiment score: {cm.get("sentiment_score", 0):.3f} (range: -1 to 1)\n'
            f'Competitive displacement: {cm.get("competitive_displacement", 0):.3f}\n'
            f'Recommendation strength: {cm.get("recommendation_strength", 0):.3f}\n'
            f'Omission severity: {cm.get("omission_severity", 0):.3f}\n\n'
            f'Engine tentative classification:\n'
            f'  brand_mentioned: {computed.get("brand_mentioned", "?")}\n'
            f'  framing: {computed.get("framing", "?")}\n'
            f'  brand_role: {computed.get("brand_role", "?")}\n'
            f'  comparative_position: {computed.get("comparative_position", "?")}\n'
            f'  confidence: {computed.get("confidence_score", 0):.2f} (LOW — that\'s why you\'re reviewing)\n'
            f'  reasoning: {computed.get("reasoning", "")}\n\n'
            f'━━━ CONTEXT ━━━\n'
            f'Industry: {brand.industry or "N/A"}\n'
            f'Category: {brand.specific_category or "N/A"}\n'
            f'Stage: {context["stage_name"]}\n'
            f'Dimension: {context["dimension_name"]}\n'
            f'Competitors: {", ".join(context.get("competitor_list", [])) or "None"}\n\n'
            f'━━━ RESPONSE EXCERPT ━━━\n'
            f'{truncated}\n'
            f'━━━ END ━━━\n\n'
            f'TASK: Review the pre-computed data AND the response excerpt. '
            f'Confirm or correct the engine\'s tentative classification. '
            f'Focus on the AMBIGUOUS aspects — the engine is uncertain.\n\n'
            f'Return ONLY valid JSON with these fields:\n'
            f'{{"brand_mentioned":"mentioned|not_mentioned|implicitly_referenced",'
            f'"brand_role":"primary_recommendation|secondary_option|neutral_reference|negative_example|not_present",'
            f'"framing":"positive|neutral|negative|cautious|risk_flagged",'
            f'"comparative_position":"wins|loses|mixed|uncompared",'
            f'"omission_flag":true/false,'
            f'"confidence_score":0.0-1.0,'
            f'"evidence_spans":[{{"text":"quote","justification":"why"}}],'
            f'"reasoning":"one sentence",'
            f'"attribution_reason":"why AI treats brand this way",'
            f'"attribution_factors":[{{"factor":"...","description":"...","weight":"high|medium|low"}}],'
            f'"source_indicators":[{{"type":"...","likely_present":true,"signal":"..."}}]}}'
        )

    # ═══════════════════════════════════════════════════════════════════════════
    # MODEL CALLING (uses shared client)
    # ═══════════════════════════════════════════════════════════════════════════

    def _call_classifier(self, task_prompt: str, model: str, max_tokens: int) -> dict:
        api_params: dict = {
            'model': model,
            'messages': [
                {"role": "system", "content": self.SYSTEM_PROMPT},
                {"role": "user", "content": task_prompt},
            ],
            'max_completion_tokens': max_tokens,
            'response_format': {"type": "json_object"},
        }

        # gpt-5 models don't support temperature parameter
        if 'gpt-5' not in model.lower():
            api_params['temperature'] = 0.0

        response = self.client.chat.completions.create(**api_params)

        if not response.choices:
            raise ValueError("No choices in API response")

        content = response.choices[0].message.content
        if not content or not content.strip():
            finish_reason = response.choices[0].finish_reason
            raise ValueError(f"Empty content (finish_reason={finish_reason})")

        return self._parse_json(content.strip())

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
    def _parse_json(content: str) -> dict:
        """Parse JSON with multiple fallback strategies."""
        # 1. Direct
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            pass

        # 2. Strip markdown fences
        if content.startswith("```"):
            lines = content.split('\n')
            end_idx = len(lines)
            for i in range(len(lines) - 1, 0, -1):
                if lines[i].strip() == '```':
                    end_idx = i
                    break
            try:
                return json.loads('\n'.join(lines[1:end_idx]))
            except json.JSONDecodeError:
                pass

        # 3. Extract first balanced { … }
        start = content.find('{')
        if start != -1:
            depth = 0
            for i in range(start, len(content)):
                if content[i] == '{':
                    depth += 1
                elif content[i] == '}':
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(content[start:i + 1])
                        except json.JSONDecodeError:
                            break

        raise ValueError(f"Cannot parse JSON: {content[:200]}…")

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

    def _needs_escalation(self, classification: Optional[dict]) -> bool:
        if classification is None:
            return True
        confidence = Decimal(str(classification.get('confidence_score', 0)))
        if confidence < self.CONFIDENCE_THRESHOLD:
            return True
        if self._has_conflicting_signals(classification):
            return True
        return False

    @staticmethod
    def _has_conflicting_signals(c: dict) -> bool:
        bm = c.get('brand_mentioned', 'not_mentioned')
        br = c.get('brand_role', 'not_present')
        if bm in ('mentioned', 'implicitly_referenced') and br == 'not_present':
            return True
        if bm == 'not_mentioned' and br != 'not_present':
            return True
        return False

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

    ANALYSIS_MODEL = 'gpt-5'
    FALLBACK_MODEL = 'gpt-5-mini'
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

            resp_prev = ''
            if sig.sampling_execution and sig.sampling_execution.response_text:
                resp_prev = sig.sampling_execution.response_text[:100]

            signal_details.append({
                'prompt': sig.prompt.text[:120],
                'prompt_type': sig.prompt.prompt_type,
                'stage': stage,
                'dimension': sig.prompt.dimension.name,
                'brand_mentioned': sig.brand_mentioned,
                'brand_role': sig.brand_role,
                'framing': sig.framing,
                'omission': sig.omission_flag,
                'confidence': float(sig.confidence_score),
                'evidence': [{'text': e.get('text', '')[:100], 'justification': e.get('justification', '')[:80]} for e in (sig.evidence_spans or [])[:1]],
                'response_preview': resp_prev,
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
            f"Breakdown by Prompt Type:\n{json.dumps(prompt_types, indent=2)}\n\n"
            f"Breakdown by Decision Stage:\n{json.dumps(stages, indent=2)}\n\n"
            f"━━━ INDIVIDUAL SIGNALS ━━━\n"
            f"{json.dumps(signal_details, indent=2)}\n\n"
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
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            pass
        start = content.find('{')
        if start != -1:
            depth = 0
            for i in range(start, len(content)):
                if content[i] == '{':
                    depth += 1
                elif content[i] == '}':
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(content[start:i + 1])
                        except json.JSONDecodeError:
                            break
        raise ValueError(f"Cannot parse analysis JSON: {content[:200]}…")
