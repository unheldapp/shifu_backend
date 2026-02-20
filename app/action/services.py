"""
Action Engine Service v2

Improved hybrid architecture:
  Phase 1 — Intent-weighted trigger detection (deterministic, auditable)
  Phase 2 — Trigger clustering with competitive intelligence
  Phase 3 — Parallel AI recommendation generation (action-type-specific prompts)
  Phase 4 — Deduplication + exploratory insight mining
  Phase 5 — Enhanced executive brief with competitive landscape
  Phase 6 — Atomic persistence

Key improvements over v1:
  - Intent-type weighting: 'decide' prompts count 1.5× vs 'explain'
  - Prompt role awareness: canonical vs exploratory vs stress
  - Competitor extraction: which competitors are winning, where, and why
  - Action-type-specific AI prompts (coverage vs framing vs proof)
  - Cross-cluster context: AI sees the full picture, not just one cluster
  - Parallel AI calls via thread pool
  - Deduplication pass to merge overlapping recommendations
  - Exploratory/stress signal mining for narrative intelligence
"""

import json
import logging
import re
import threading
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Optional, Any, Tuple

from django.conf import settings
from django.db import transaction, close_old_connections

from openai import OpenAI

from app.brand.models import Brand
from app.framing.models import DecisionSignal
from app.influence.models import InfluenceScore, InfluenceDriver
from app.sampling.models import SamplingRun, SamplingPromptExecution
from .models import ActionPlan, ActionRecommendation, ActionEvidence

logger = logging.getLogger(__name__)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# DATA CLASSES
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

@dataclass
class Trigger:
    """A single rule-based trigger detected from the data."""
    trigger_type: str            # e.g. 'omission', 'negative_framing', ...
    stage_name: str
    dimension_name: str
    dimension_weight: float
    stage_weight: float
    severity: str                # 'critical', 'high', 'medium', 'low'
    signal: Optional[DecisionSignal] = None
    influence_score: Optional[InfluenceScore] = None
    driver: Optional[InfluenceDriver] = None
    detail: str = ''
    # v2 additions
    intent_type: str = 'explain'
    prompt_set_role: str = 'exploratory'
    intent_severity_multiplier: float = 1.0


@dataclass
class CompetitorIntel:
    """Competitive intelligence extracted from signals."""
    competitor_name: str
    win_count: int = 0
    mention_count: int = 0
    stages: List[str] = field(default_factory=list)
    dimensions: List[str] = field(default_factory=list)
    sample_contexts: List[str] = field(default_factory=list)  # short excerpts


@dataclass
class TriggerCluster:
    """Grouped triggers that will become a single action."""
    stage_name: str
    dimension_name: str
    dimension_weight: float
    stage_weight: float
    dominant_trigger_type: str
    dominant_action_type: str
    triggers: List[Trigger] = field(default_factory=list)
    signals: List[DecisionSignal] = field(default_factory=list)
    drivers: List[InfluenceDriver] = field(default_factory=list)
    influence_score: Optional[InfluenceScore] = None
    # v2 additions
    competitor_intel: Dict[str, CompetitorIntel] = field(default_factory=dict)
    intent_distribution: Dict[str, int] = field(default_factory=dict)
    role_distribution: Dict[str, int] = field(default_factory=dict)

    @property
    def severity(self):
        order = {'critical': 0, 'high': 1, 'medium': 2, 'low': 3}
        if not self.triggers:
            return 'low'
        return min(self.triggers, key=lambda t: order.get(t.severity, 3)).severity

    @property
    def signal_count(self):
        return len(self.signals)


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# CONSTANTS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

# Trigger thresholds
INFLUENCE_DROP_DELTA = 0.08
LOW_SCORE_THRESHOLD = 40.0
COVERAGE_SCORE_THRESHOLD = 60.0   # Dimensions below this with no other triggers get a catch-all
OMISSION_WEIGHT_MIN = 0.15
NEGATIVE_FRAMING_WEIGHT_MIN = 0.15
WEAK_COVERAGE_RATIO = 0.60
CONFIDENCE_MIN = 0.40

# Intent severity multipliers — 'decide' prompts matter most
INTENT_SEVERITY_MULTIPLIER = {
    'decide': 1.5,
    'compare': 1.3,
    'evaluate': 1.2,
    'warn': 1.1,
    'explain': 1.0,
}

# Priority scoring
URGENCY_MULTIPLIER = {
    'critical': Decimal('1.00'),
    'high': Decimal('0.75'),
    'medium': Decimal('0.50'),
    'low': Decimal('0.25'),
}
EFFORT_FACTOR = {
    'low': Decimal('1.00'),
    'medium': Decimal('0.60'),
    'high': Decimal('0.30'),
}

# Stage weights
DEFAULT_STAGE_WEIGHTS = {
    'awareness': 0.10,
    'consideration': 0.20,
    'comparison': 0.20,
    'trust / risk': 0.30,
    'conversion / choice': 0.20,
}

# Action-type mapping
TRIGGER_TO_ACTION_TYPE = {
    'omission': 'coverage',
    'weak_coverage': 'coverage',
    'negative_framing': 'framing',
    'competitive_disadvantage': 'representation',
    'low_absolute': 'proof',
    'influence_drop': None,
}

# AI configuration
PRIMARY_MODEL = 'gpt-5-mini'
FALLBACK_MODEL = 'gpt-5'
MAX_COMPLETION_TOKENS = 4000
MAX_ACTIONS_PER_PLAN = 15
MAX_WORKERS = 6   # parallel AI calls for recommendation generation
BATCH_SIZE = 4     # clusters per batched LLM call (3-5 range)

# Model pricing (per 1M tokens)
MODEL_PRICING = {
    'gpt-5-mini': {'input': 0.30, 'output': 1.20},
    'gpt-5': {'input': 2.00, 'output': 8.00},
}

# Root cause descriptions (shared by batch and individual recommendation generation)
ROOT_CAUSE_DESCRIPTIONS = {
    'web_presence': 'Brand lacks sufficient indexed web content for AI recognition',
    'competitive_content': 'Competitors have stronger content signals in AI training data',
    'category_association': 'AI does not strongly associate this brand with the category',
    'brand_familiarity': 'AI recognizes the brand but lacks strong opinion signals',
    'content_recency': 'Content in AI training data may be outdated or stale',
    'structured_data': 'Brand lacks structured data (schema.org, knowledge graph entries)',
    'authority_signals': 'Insufficient third-party validation or authority signals',
    'third_party_validation': 'Missing reviews, endorsements, or independent assessments',
}

# Trigger descriptions (shared by batch and individual recommendation generation)
TRIGGER_DESCRIPTIONS = {
    'influence_drop': 'Influence score is declining \u2014 something changed in how AI perceives this brand.',
    'omission': 'Brand is being omitted from AI responses where it should appear.',
    'competitive_disadvantage': 'Competitors are being recommended or ranked above this brand.',
    'negative_framing': 'AI is framing this brand with negative, cautious, or risk language.',
    'low_absolute': 'Influence score is critically low even without trend data.',
    'weak_coverage': 'Brand is invisible \u2014 not mentioned in the majority of relevant prompts.',
}

# Action-type-specific system prompts
ACTION_TYPE_SYSTEM_PROMPTS = {
    'coverage': (
        "You are a senior AI visibility strategist specialising in brand coverage gaps. "
        "When a brand is MISSING from AI responses, you diagnose WHY (insufficient web "
        "presence, poor structured data, missing from training corpora, weak category "
        "association) and prescribe specific content, technical, and positioning fixes. "
        "Every recommendation must trace to real evidence. Return ONLY valid JSON."
    ),
    'framing': (
        "You are a senior brand narrative strategist specialising in AI perception. "
        "When AI frames a brand negatively, cautiously, or with risk language, you "
        "diagnose the root cause (outdated information, competitor comparison bias, "
        "missing trust signals, negative press) and prescribe specific narrative, "
        "content, and positioning corrections. "
        "Every recommendation must trace to real evidence. Return ONLY valid JSON."
    ),
    'representation': (
        "You are a senior competitive positioning strategist specialising in AI-driven "
        "comparisons. When competitors outrank a brand in AI responses, you diagnose "
        "WHY (feature gaps, weaker claims, less authoritative content, missing "
        "differentiation) and prescribe specific competitive positioning fixes. "
        "Every recommendation must trace to real evidence. Return ONLY valid JSON."
    ),
    'proof': (
        "You are a senior brand credibility strategist specialising in AI trust signals. "
        "When AI doesn't trust or recommend a brand, you diagnose WHY (missing third-party "
        "validation, weak evidence base, no clinical/research backing, insufficient "
        "authority signals) and prescribe specific credibility-building actions. "
        "Every recommendation must trace to real evidence. Return ONLY valid JSON."
    ),
}


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# SERVICE
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

class ActionEngineService:
    """
    Hybrid rule-based + AI-powered action engine v2.

    1. Detect triggers (deterministic rules, intent-weighted)
    2. Cluster related triggers with competitive intelligence
    3. Generate AI-powered recommendations per cluster (PARALLEL, action-type-specific)
    4. Dedup + extract exploratory insights
    5. Generate enhanced executive brief
    6. Persist plan + actions + evidence
    """

    def __init__(self):
        self._client = None
        self._total_cost = Decimal('0.0000')
        self._cost_lock = threading.Lock()

    @property
    def client(self):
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

    # ── Public API ────────────────────────────────────────────────────────

    def generate_action_plan(
        self,
        sampling_run: SamplingRun,
        brand: Brand,
        verbose: bool = False,
    ) -> dict:
        """Main entry point. Returns a summary dict."""
        if verbose:
            print(f"\n{'='*60}")
            print(f"  Action Engine v2 — Remediation & Optimisation")
            print(f"  Brand: {brand.name}")
            print(f"  Run:   {sampling_run.id}")
            print(f"{'='*60}\n")

        self._total_cost = Decimal('0.0000')

        # Pre-fetch all data once
        all_signals = list(
            DecisionSignal.objects.filter(
                sampling_run=sampling_run, brand=brand
            ).select_related(
                'prompt__dimension__stage',
                'prompt__dimension',
                'prompt',
                'sampling_execution',
            )
        )

        # ── Phase 1: Detect triggers ──────────────────────────────────
        triggers = self._detect_triggers(sampling_run, brand, all_signals, verbose)
        if not triggers:
            if verbose:
                print("  No triggers detected — brand is performing well. Done.\n")
            # Still generate insight mining if exploratory/stress signals exist
            narrative_insights = self._mine_exploratory_insights(
                all_signals, brand, verbose
            )
            return {
                'status': 'no_triggers',
                'total_actions': 0,
                'narrative_insights': narrative_insights,
            }

        if verbose:
            print(f"\n  Phase 1 complete: {len(triggers)} triggers detected\n")

        # ── Phase 2: Cluster ──────────────────────────────────────────
        clusters = self._cluster_triggers(triggers, sampling_run, brand, all_signals, verbose)

        if verbose:
            print(f"  Phase 2 complete: {len(clusters)} action clusters\n")

        # ── Phase 3: Generate AI recommendations (PARALLEL) ──────────
        recommendations = self._generate_recommendations_parallel(
            clusters, brand, sampling_run, verbose
        )

        if verbose:
            print(f"\n  Phase 3 complete: {len(recommendations)} recommendations generated\n")

        # ── Phase 4: Dedup + insight mining ───────────────────────────
        recommendations = self._deduplicate_recommendations(recommendations, verbose)
        narrative_insights = self._mine_exploratory_insights(
            all_signals, brand, verbose
        )

        # Score & rank
        recommendations.sort(key=lambda r: float(r['priority_score']), reverse=True)
        recommendations = recommendations[:MAX_ACTIONS_PER_PLAN]

        if verbose:
            print(f"  Phase 4 complete: {len(recommendations)} after dedup, "
                  f"{len(narrative_insights)} narrative insights\n")

        # ── Phase 5: Executive brief ──────────────────────────────────
        overall_score = InfluenceScore.objects.filter(
            sampling_run=sampling_run, brand=brand, level='overall'
        ).first()
        overall_normalized = float(overall_score.normalized_score) if overall_score else 0.0

        # Compile competitive landscape for brief
        all_competitor_intel = {}
        for cluster in clusters:
            for name, intel in cluster.competitor_intel.items():
                if name not in all_competitor_intel:
                    all_competitor_intel[name] = intel
                else:
                    existing = all_competitor_intel[name]
                    existing.win_count += intel.win_count
                    existing.mention_count += intel.mention_count

        # Compute discovery gap for the brief
        discovery_gap = self._compute_discovery_gap(all_signals, brand)

        executive_brief = self._generate_executive_brief(
            recommendations, brand, overall_normalized,
            all_competitor_intel, narrative_insights, verbose,
            discovery_gap=discovery_gap,
        )

        # ── Phase 6: Persist ──────────────────────────────────────────
        plan = self._persist(
            sampling_run, brand, recommendations,
            executive_brief, overall_normalized, narrative_insights, verbose
        )

        # ── Attribution: Content audit (disabled — shipping later) ──
        # Content audit + generation is manual-only for now.
        # To re-enable, uncomment the block below:
        #
        # try:
        #     from app.attribution.tasks import run_content_audit
        #     run_content_audit.delay(
        #         str(sampling_run.id),
        #         str(brand.brand_id),
        #         str(plan.id),
        #     )
        #     if verbose:
        #         print("  Attribution: Content audit queued via Celery\n")
        # except Exception as e:
        #     logger.warning(f"Failed to queue content audit: {e}")
        #     if verbose:
        #         print(f"  Attribution: Could not queue audit ({str(e)[:60]})\n")

        # ── Summary ───────────────────────────────────────────────────
        summary = {
            'status': 'completed',
            'plan_id': str(plan.id),
            'total_actions': plan.total_actions,
            'critical_count': plan.critical_count,
            'high_count': plan.high_count,
            'medium_count': plan.medium_count,
            'low_count': plan.low_count,
            'brand_influence_score': overall_normalized,
            'generation_cost_usd': float(self._total_cost),
            'narrative_insights': narrative_insights,
            'competitors_identified': list(all_competitor_intel.keys()),
        }

        if verbose:
            print(f"\n{'─'*60}")
            print(f"  Action plan generated.")
            print(f"  Total actions: {plan.total_actions}")
            print(f"    Critical: {plan.critical_count}")
            print(f"    High:     {plan.high_count}")
            print(f"    Medium:   {plan.medium_count}")
            print(f"    Low:      {plan.low_count}")
            print(f"  Cost: ${self._total_cost:.4f}")
            print(f"{'─'*60}\n")
            print(f"\n  EXECUTIVE BRIEF:\n  {executive_brief}\n")
            for i, rec in enumerate(recommendations, 1):
                print(f"  {i}. [{rec['urgency'].upper()}] {rec['title']}")
                print(f"     Type: {rec['action_type']} | Trigger: {rec['trigger_type']}")
                print(f"     Priority: {rec['priority_score']:.4f} | Evidence: {rec['evidence_count']} signals")
                print()

        return summary

    # ══════════════════════════════════════════════════════════════════════
    # PHASE 1 — INTENT-WEIGHTED TRIGGER DETECTION
    # ══════════════════════════════════════════════════════════════════════

    def _detect_triggers(
        self,
        sampling_run: SamplingRun,
        brand: Brand,
        signals: List[DecisionSignal],
        verbose: bool = False,
    ) -> List[Trigger]:
        """Scan influence scores and decision signals for actionable triggers.
        Now with intent-type weighting and prompt role tracking."""

        triggers: List[Trigger] = []

        dimension_scores = list(
            InfluenceScore.objects.filter(
                sampling_run=sampling_run, brand=brand, level='dimension'
            )
        )
        dim_score_map = {ds.level_ref_id: ds for ds in dimension_scores}

        stage_scores = list(
            InfluenceScore.objects.filter(
                sampling_run=sampling_run, brand=brand, level='stage'
            )
        )

        drivers = list(
            InfluenceDriver.objects.filter(
                influence_score__sampling_run=sampling_run,
                influence_score__brand=brand,
                influence_score__level='dimension',
            )
        )
        driver_by_signal = {d.signal_id: d for d in drivers}

        if verbose:
            print(f"  Phase 1: Scanning {len(signals)} signals, "
                  f"{len(dimension_scores)} dimension scores, "
                  f"{len(stage_scores)} stage scores\n")

        # Helper to get intent multiplier from a signal
        def _get_intent_mult(sig: DecisionSignal) -> Tuple[float, str, str]:
            intent = getattr(sig.prompt, 'intent_type', 'explain') or 'explain'
            role = getattr(sig.prompt, 'prompt_set_role', 'exploratory') or 'exploratory'
            mult = INTENT_SEVERITY_MULTIPLIER.get(intent, 1.0)
            return mult, intent, role

        # ─── Rule 1: Influence drops ────────────────────────────────
        for ds in dimension_scores:
            if ds.direction == 'down' and ds.delta is not None:
                if abs(float(ds.delta)) > INFLUENCE_DROP_DELTA:
                    stage_name = (ds.metadata or {}).get('stage_name', 'Unknown')
                    sw = _stage_weight(stage_name)
                    dw = float(ds.weight_used)
                    sev = _severity_from_weights(sw, dw)
                    triggers.append(Trigger(
                        trigger_type='influence_drop',
                        stage_name=stage_name,
                        dimension_name=ds.level_ref_name,
                        dimension_weight=dw,
                        stage_weight=sw,
                        severity=sev,
                        influence_score=ds,
                        detail=f"Influence dropped by {float(ds.delta):+.4f} "
                               f"(normalised: {ds.normalized_score})",
                    ))
                    if verbose:
                        print(f"    [influence_drop] {ds.level_ref_name}: "
                              f"delta={float(ds.delta):+.4f}")

        for ss in stage_scores:
            if ss.direction == 'down' and ss.delta is not None:
                if abs(float(ss.delta)) > INFLUENCE_DROP_DELTA:
                    sw = _stage_weight(ss.level_ref_name)
                    triggers.append(Trigger(
                        trigger_type='influence_drop',
                        stage_name=ss.level_ref_name,
                        dimension_name=f'{ss.level_ref_name} (stage-level)',
                        dimension_weight=float(ss.weight_used),
                        stage_weight=sw,
                        severity='critical' if sw >= 0.25 else 'high',
                        influence_score=ss,
                        detail=f"Stage influence dropped by {float(ss.delta):+.4f}",
                    ))

        # ─── Rule 2: Omissions ──────────────────────────────────────
        omission_signals = [s for s in signals if s.omission_flag]
        for sig in omission_signals:
            dim = sig.prompt.dimension
            dw = float(dim.weight)
            if dw < OMISSION_WEIGHT_MIN:
                continue
            stage_name = dim.stage.name
            sw = _stage_weight(stage_name)
            mult, intent, role = _get_intent_mult(sig)
            base_sev = _severity_from_weights(sw, dw)
            sev = _boost_severity(base_sev, mult)
            triggers.append(Trigger(
                trigger_type='omission',
                stage_name=stage_name,
                dimension_name=dim.name,
                dimension_weight=dw,
                stage_weight=sw,
                severity=sev,
                signal=sig,
                driver=driver_by_signal.get(sig.id),
                detail=f"Brand omitted: {sig.prompt.text[:80]}",
                intent_type=intent,
                prompt_set_role=role,
                intent_severity_multiplier=mult,
            ))
            if verbose:
                print(f"    [omission] {dim.name} (intent={intent}, ×{mult}): "
                      f"{sig.prompt.text[:60]}…")

        # ─── Rule 3: Competitive disadvantage ───────────────────────
        losing_signals = [
            s for s in signals
            if s.comparative_position == 'loses'
            and float(s.confidence_score) >= CONFIDENCE_MIN
        ]
        for sig in losing_signals:
            dim = sig.prompt.dimension
            dw = float(dim.weight)
            stage_name = dim.stage.name
            sw = _stage_weight(stage_name)
            mult, intent, role = _get_intent_mult(sig)
            base_sev = _severity_from_weights(sw, dw)
            sev = _boost_severity(base_sev, mult)
            triggers.append(Trigger(
                trigger_type='competitive_disadvantage',
                stage_name=stage_name,
                dimension_name=dim.name,
                dimension_weight=dw,
                stage_weight=sw,
                severity=sev,
                signal=sig,
                driver=driver_by_signal.get(sig.id),
                detail=f"Competitor wins: {sig.prompt.text[:80]}",
                intent_type=intent,
                prompt_set_role=role,
                intent_severity_multiplier=mult,
            ))
            if verbose:
                print(f"    [competitive_disadvantage] {dim.name} (intent={intent})")

        # ─── Rule 4: Negative / risk framing ───────────────────────
        negative_signals = [
            s for s in signals
            if s.framing in ('negative', 'risk_flagged')
            or (s.framing == 'cautious'
                and float(s.prompt.dimension.weight) >= 0.30)
        ]
        for sig in negative_signals:
            dim = sig.prompt.dimension
            dw = float(dim.weight)
            if dw < NEGATIVE_FRAMING_WEIGHT_MIN:
                continue
            stage_name = dim.stage.name
            sw = _stage_weight(stage_name)
            mult, intent, role = _get_intent_mult(sig)
            base_sev = _severity_from_weights(sw, dw)
            sev = _boost_severity(base_sev, mult)
            triggers.append(Trigger(
                trigger_type='negative_framing',
                stage_name=stage_name,
                dimension_name=dim.name,
                dimension_weight=dw,
                stage_weight=sw,
                severity=sev,
                signal=sig,
                driver=driver_by_signal.get(sig.id),
                detail=f"Framing={sig.framing}: {sig.prompt.text[:80]}",
                intent_type=intent,
                prompt_set_role=role,
                intent_severity_multiplier=mult,
            ))
            if verbose:
                print(f"    [negative_framing] {dim.name}: "
                      f"{sig.framing} (intent={intent})")

        # ─── Rule 5: Low absolute score ─────────────────────────────
        covered_dims = {
            t.dimension_name for t in triggers if t.trigger_type == 'influence_drop'
        }
        for ds in dimension_scores:
            if ds.level_ref_name in covered_dims:
                continue
            if float(ds.normalized_score) < LOW_SCORE_THRESHOLD:
                dw = float(ds.weight_used)
                if dw < 0.15:
                    continue
                stage_name = (ds.metadata or {}).get('stage_name', 'Unknown')
                sw = _stage_weight(stage_name)
                sev = _severity_from_weights(sw, dw)
                triggers.append(Trigger(
                    trigger_type='low_absolute',
                    stage_name=stage_name,
                    dimension_name=ds.level_ref_name,
                    dimension_weight=dw,
                    stage_weight=sw,
                    severity=sev,
                    influence_score=ds,
                    detail=f"Low score: {ds.normalized_score}/100",
                ))
                if verbose:
                    print(f"    [low_absolute] {ds.level_ref_name}: "
                          f"{ds.normalized_score}/100")

        # ─── Rule 5b: Catch-all for underperforming dimensions ────
        # Ensures every dimension below the winning threshold (60) gets
        # at least one trigger, even if no signal-based rules fired.
        all_covered_dims = {t.dimension_name for t in triggers}
        for ds in dimension_scores:
            if ds.level_ref_name in all_covered_dims:
                continue
            score_val = float(ds.normalized_score)
            if score_val < COVERAGE_SCORE_THRESHOLD:
                dw = float(ds.weight_used)
                if dw < 0.15:
                    continue
                stage_name = (ds.metadata or {}).get('stage_name', 'Unknown')
                sw = _stage_weight(stage_name)
                sev = _severity_from_weights(sw, dw)
                triggers.append(Trigger(
                    trigger_type='low_absolute',
                    stage_name=stage_name,
                    dimension_name=ds.level_ref_name,
                    dimension_weight=dw,
                    stage_weight=sw,
                    severity=sev,
                    influence_score=ds,
                    detail=f"Below target: {ds.normalized_score}/100 (target: 60+)",
                ))
                if verbose:
                    print(f"    [below_target] {ds.level_ref_name}: "
                          f"{ds.normalized_score}/100")

        # ─── Rule 6: Weak coverage ──────────────────────────────────
        dim_signal_counts: Dict[str, Dict[str, Any]] = {}
        for sig in signals:
            dim = sig.prompt.dimension
            key = dim.name
            if key not in dim_signal_counts:
                dim_signal_counts[key] = {
                    'total': 0,
                    'not_mentioned': 0,
                    'dimension': dim,
                    'signals': [],
                }
            dim_signal_counts[key]['total'] += 1
            dim_signal_counts[key]['signals'].append(sig)
            if sig.brand_mentioned == 'not_mentioned':
                dim_signal_counts[key]['not_mentioned'] += 1

        for dim_name, data in dim_signal_counts.items():
            if data['total'] == 0:
                continue
            ratio = data['not_mentioned'] / data['total']
            dim = data['dimension']
            dw = float(dim.weight)
            if ratio >= WEAK_COVERAGE_RATIO and dw >= OMISSION_WEIGHT_MIN:
                stage_name = dim.stage.name
                sw = _stage_weight(stage_name)
                sev = _severity_from_weights(sw, dw)
                for sig in data['signals']:
                    if sig.brand_mentioned == 'not_mentioned':
                        mult, intent, role = _get_intent_mult(sig)
                        triggers.append(Trigger(
                            trigger_type='weak_coverage',
                            stage_name=stage_name,
                            dimension_name=dim_name,
                            dimension_weight=dw,
                            stage_weight=sw,
                            severity=_boost_severity(sev, mult),
                            signal=sig,
                            driver=driver_by_signal.get(sig.id),
                            detail=f"Brand not mentioned in {ratio:.0%} of prompts "
                                   f"for {dim_name}",
                            intent_type=intent,
                            prompt_set_role=role,
                            intent_severity_multiplier=mult,
                        ))
                if verbose:
                    print(f"    [weak_coverage] {dim_name}: "
                          f"{data['not_mentioned']}/{data['total']} not mentioned")

        return triggers

    # ══════════════════════════════════════════════════════════════════════
    # PHASE 2 — CLUSTERING WITH COMPETITIVE INTELLIGENCE
    # ══════════════════════════════════════════════════════════════════════

    def _cluster_triggers(
        self,
        triggers: List[Trigger],
        sampling_run: SamplingRun,
        brand: Brand,
        all_signals: List[DecisionSignal],
        verbose: bool = False,
    ) -> List[TriggerCluster]:
        """Group triggers by (stage, dimension) into action candidates.
        Now with competitive intelligence, intent distribution, and role tracking."""

        buckets: Dict[tuple, List[Trigger]] = defaultdict(list)
        for t in triggers:
            key = (t.stage_name, t.dimension_name)
            buckets[key].append(t)

        # Pre-compute competitor data from ALL signals
        competitor_names = list(
            sampling_run.decision_space.competitors.values_list('name', flat=True)
        )

        clusters: List[TriggerCluster] = []

        for (stage_name, dim_name), group in buckets.items():
            # Dominant trigger type
            type_counts: Dict[str, int] = defaultdict(int)
            for t in group:
                type_counts[t.trigger_type] += 1
            dominant_trigger = max(type_counts, key=lambda k: type_counts[k])

            # Map to action type
            action_type = TRIGGER_TO_ACTION_TYPE.get(dominant_trigger)
            if action_type is None:
                secondary_types = [t.trigger_type for t in group if t.trigger_type != 'influence_drop']
                if secondary_types:
                    secondary_dominant = max(set(secondary_types), key=secondary_types.count)
                    action_type = TRIGGER_TO_ACTION_TYPE.get(secondary_dominant, 'framing')
                else:
                    action_type = 'proof'

            # Collect unique signals and drivers
            signal_set = {}
            driver_list = []
            inf_score = None
            for t in group:
                if t.signal and t.signal.id not in signal_set:
                    signal_set[t.signal.id] = t.signal
                if t.driver:
                    driver_list.append(t.driver)
                if t.influence_score and inf_score is None:
                    inf_score = t.influence_score

            if inf_score is None:
                inf_score = InfluenceScore.objects.filter(
                    sampling_run=sampling_run,
                    brand=brand,
                    level='dimension',
                    level_ref_name=dim_name,
                ).first()

            # ── NEW: Intent distribution ────────────────────────────
            intent_dist: Dict[str, int] = defaultdict(int)
            role_dist: Dict[str, int] = defaultdict(int)
            for t in group:
                intent_dist[t.intent_type] += 1
                role_dist[t.prompt_set_role] += 1

            # ── NEW: Competitive intelligence ───────────────────────
            comp_intel: Dict[str, CompetitorIntel] = {}
            for sig in signal_set.values():
                if sig.comparative_position == 'loses' and sig.sampling_execution:
                    resp_text = sig.sampling_execution.response_text or ''
                    for comp_name in competitor_names:
                        if re.search(r'\b' + re.escape(comp_name) + r'\b', resp_text, re.IGNORECASE):
                            if comp_name not in comp_intel:
                                comp_intel[comp_name] = CompetitorIntel(
                                    competitor_name=comp_name,
                                )
                            comp_intel[comp_name].win_count += 1
                            comp_intel[comp_name].stages.append(stage_name)
                            comp_intel[comp_name].dimensions.append(dim_name)
                            # Grab a context snippet around the competitor mention
                            match = re.search(re.escape(comp_name), resp_text, re.IGNORECASE)
                            if match:
                                idx = match.start()
                                start = max(0, idx - 50)
                                end = min(len(resp_text), idx + 100)
                                snippet = resp_text[start:end]
                                comp_intel[comp_name].sample_contexts.append(snippet)

            cluster = TriggerCluster(
                stage_name=stage_name,
                dimension_name=dim_name,
                dimension_weight=group[0].dimension_weight,
                stage_weight=group[0].stage_weight,
                dominant_trigger_type=dominant_trigger,
                dominant_action_type=action_type,
                triggers=group,
                signals=list(signal_set.values()),
                drivers=driver_list,
                influence_score=inf_score,
                competitor_intel=comp_intel,
                intent_distribution=dict(intent_dist),
                role_distribution=dict(role_dist),
            )
            clusters.append(cluster)

        # Sort by severity
        severity_order = {'critical': 0, 'high': 1, 'medium': 2, 'low': 3}
        clusters.sort(key=lambda c: severity_order.get(c.severity, 3))

        if verbose:
            for c in clusters:
                comp_str = ', '.join(f'{n}({i.win_count}w)' for n, i in c.competitor_intel.items())
                print(f"    Cluster: {c.stage_name}/{c.dimension_name} "
                      f"[{c.dominant_trigger_type} → {c.dominant_action_type}] "
                      f"({c.signal_count} signals, severity={c.severity})")
                if comp_str:
                    print(f"      Competitors: {comp_str}")
                print(f"      Intents: {c.intent_distribution}")

        return clusters

    # ══════════════════════════════════════════════════════════════════════
    # PHASE 3 — PARALLEL AI RECOMMENDATION GENERATION
    # ══════════════════════════════════════════════════════════════════════

    def _generate_recommendations_parallel(
        self,
        clusters: List[TriggerCluster],
        brand: Brand,
        sampling_run: SamplingRun,
        verbose: bool = False,
    ) -> List[dict]:
        """Generate AI recommendations for all clusters using batched LLM calls.

        Groups clusters into batches of BATCH_SIZE (3-5) and makes one LLM call
        per batch instead of one per cluster. Falls back to individual calls on
        batch failure.
        """

        if verbose:
            print(f"  Phase 3: Generating {len(clusters)} recommendations "
                  f"(batched, {BATCH_SIZE} per call, max {MAX_WORKERS} parallel)…\n")

        # Build cross-cluster summary for context awareness
        cross_cluster_summary = self._build_cross_cluster_summary(clusters)

        # Group clusters into batches of BATCH_SIZE
        batches: List[List[TriggerCluster]] = []
        for i in range(0, len(clusters), BATCH_SIZE):
            batches.append(clusters[i:i + BATCH_SIZE])

        if verbose:
            print(f"    {len(clusters)} clusters grouped into {len(batches)} batches\n")

        recommendations = []
        errors = []

        def _gen_batch(batch: List[TriggerCluster]) -> List[dict]:
            """Thread worker: batched AI call, no DB writes."""
            try:
                close_old_connections()
                # Single-cluster batches fall through to individual method
                if len(batch) == 1:
                    result = self._generate_recommendation(
                        batch[0], brand, sampling_run, cross_cluster_summary, verbose=False,
                    )
                    return [result] if result else []
                return self._generate_recommendations_batch(
                    batch, brand, sampling_run, cross_cluster_summary, verbose=False,
                )
            except Exception as e:
                # Batch failed — fall back to individual calls
                logger.warning(f"Batch recommendation failed, falling back to individual: {e}")
                fallback_results = []
                for cluster in batch:
                    try:
                        close_old_connections()
                        result = self._generate_recommendation(
                            cluster, brand, sampling_run, cross_cluster_summary, verbose=False,
                        )
                        if result:
                            fallback_results.append(result)
                    except Exception as inner_e:
                        fallback_results.append({
                            '_error': str(inner_e),
                            '_cluster': f"{cluster.stage_name}/{cluster.dimension_name}",
                        })
                return fallback_results

        with ThreadPoolExecutor(max_workers=MAX_WORKERS) as pool:
            futures = {pool.submit(_gen_batch, b): b for b in batches}
            done_count = 0
            for future in as_completed(futures):
                batch = futures[future]
                batch_results = future.result()
                for result in batch_results:
                    done_count += 1
                    if result and '_error' not in result:
                        recommendations.append(result)
                        cluster = result.get('cluster')
                        if verbose and cluster:
                            print(f"    [{done_count}/{len(clusters)}] OK "
                                  f"{cluster.stage_name}/{cluster.dimension_name}")
                    else:
                        error_msg = result.get('_error', 'Unknown') if result else 'None returned'
                        errors.append(error_msg)
                        if verbose:
                            cluster_name = result.get('_cluster', '?') if result else '?'
                            print(f"    [{done_count}/{len(clusters)}] FAIL "
                                  f"{cluster_name}: {error_msg[:60]}")

        if errors and verbose:
            print(f"\n  {len(errors)} recommendation(s) failed")

        return recommendations

    def _build_cross_cluster_summary(self, clusters: List[TriggerCluster]) -> str:
        """Build a summary of ALL clusters for cross-cluster awareness."""
        lines = []
        for c in clusters:
            comp_names = list(c.competitor_intel.keys())[:3]
            lines.append(
                f"  - {c.stage_name} / {c.dimension_name}: "
                f"{c.dominant_trigger_type} ({c.severity}), "
                f"{c.signal_count} signals"
                f"{', competitors: ' + ', '.join(comp_names) if comp_names else ''}"
            )
        return '\n'.join(lines)

    def _generate_recommendations_batch(
        self,
        clusters: List[TriggerCluster],
        brand: Brand,
        sampling_run: SamplingRun,
        cross_cluster_summary: str = '',
        verbose: bool = False,
    ) -> List[dict]:
        """Generate recommendations for 3-5 clusters in ONE LLM call.

        Builds a single prompt with shared context (brand, rules, format) at
        the top, then numbered evidence sections per cluster.  Requests a JSON
        object with a 'recommendations' array and maps results back to clusters.
        """

        if verbose:
            print(f"\n    Generating batch of {len(clusters)} recommendations …")

        # ── Shared lookup tables (module-level constants) ────────────

        # ── Build per-cluster evidence sections ───────────────────────
        cluster_sections = []
        cluster_keys = []  # parallel list of cluster_key strings for matching
        for idx, cluster in enumerate(clusters, 1):
            cluster_key = f"{cluster.stage_name}::{cluster.dimension_name}"
            cluster_keys.append(cluster_key)
            evidence_lines = []
            root_cause_counts = defaultdict(int)

            for i, sig in enumerate(cluster.signals[:5], 1):
                spans = sig.evidence_spans or []
                span_text = spans[0].get('text', '')[:150] if spans else ''
                response_excerpt = ''
                if sig.sampling_execution and sig.sampling_execution.response_text:
                    response_excerpt = sig.sampling_execution.response_text[:200]

                intent = getattr(sig.prompt, 'intent_type', 'unknown')
                role = getattr(sig.prompt, 'prompt_set_role', 'unknown')

                lines = (
                    f"    {i}. Prompt: \"{sig.prompt.text[:150]}\"\n"
                    f"       Intent: {intent} | Role: {role}\n"
                    f"       AI framed brand as: {sig.framing} / Role: {sig.brand_role} / "
                    f"Mentioned: {sig.brand_mentioned}\n"
                    f"       Omission: {'YES' if sig.omission_flag else 'no'} / "
                    f"Position: {sig.comparative_position} / "
                    f"Confidence: {sig.confidence_score}\n"
                    f"       Evidence: \"{span_text}\"\n"
                    f"       Response excerpt: \"{response_excerpt}\""
                )
                if sig.attribution_reason:
                    lines += f"\n       ROOT CAUSE: {sig.attribution_reason[:200]}"
                if sig.attribution_factors:
                    factors_str = ', '.join(
                        f'{f.get("factor", "?")}({f.get("weight", "?")}): {f.get("description", "")[:60]}'
                        for f in sig.attribution_factors[:3]
                    )
                    lines += f"\n       FACTORS: {factors_str}"
                computed = (sig.metadata or {}).get('computed_metrics', {})
                if computed:
                    lines += (
                        f"\n       METRICS: visibility={computed.get('visibility_score', 'N/A')}, "
                        f"sentiment={computed.get('sentiment_score', 'N/A')}, "
                        f"displacement={computed.get('competitive_displacement', 'N/A')}, "
                        f"rec_strength={computed.get('recommendation_strength', 'N/A')}"
                    )
                evidence_lines.append(lines)
                primary_factor = (sig.attribution_factors[0].get('factor', 'unknown')
                                  if sig.attribution_factors else 'unknown')
                root_cause_counts[primary_factor] += 1

            for sig in cluster.signals[5:]:
                primary_factor = (sig.attribution_factors[0].get('factor', 'unknown')
                                  if sig.attribution_factors else 'unknown')
                root_cause_counts[primary_factor] += 1

            evidence_block = '\n'.join(evidence_lines) or '    (No specific signal evidence)'

            root_cause_lines = []
            for cause, count in sorted(root_cause_counts.items(), key=lambda x: -x[1]):
                desc = ROOT_CAUSE_DESCRIPTIONS.get(cause, 'Multiple factors contributing')
                root_cause_lines.append(f"    {cause} ({count} signals): {desc}")
            root_cause_block = '\n'.join(root_cause_lines) if root_cause_lines else '    (No root causes identified)'

            comp_block_lines = []
            for comp_name, intel in cluster.competitor_intel.items():
                contexts = intel.sample_contexts[:2]
                context_str = ' | '.join(f'"{c[:100]}"' for c in contexts) if contexts else 'N/A'
                comp_block_lines.append(
                    f"    {comp_name}: wins={intel.win_count}, contexts: {context_str}"
                )
            comp_block = '\n'.join(comp_block_lines) if comp_block_lines else '    (No direct competitors detected)'

            current_score = float(cluster.influence_score.normalized_score) if cluster.influence_score else 50.0
            trigger_desc = TRIGGER_DESCRIPTIONS.get(cluster.dominant_trigger_type, 'Multiple issues detected.')
            intent_str = ', '.join(f'{k}: {v}' for k, v in cluster.intent_distribution.items())

            section = (
                f"━━━ CLUSTER {idx} ━━━\n"
                f"Cluster Key: {cluster_key}\n"
                f"Decision Stage: {cluster.stage_name} (weight: {cluster.stage_weight:.2f})\n"
                f"Decision Dimension: {cluster.dimension_name} (weight: {cluster.dimension_weight:.4f})\n"
                f"Current Influence Score: {current_score:.1f}/100\n"
                f"Trigger Type: {cluster.dominant_trigger_type}\n"
                f"Trigger: {trigger_desc}\n"
                f"Action Type: {cluster.dominant_action_type}\n"
                f"Number of contributing signals: {cluster.signal_count}\n"
                f"Query intent distribution: {intent_str}\n\n"
                f"  Competitive Landscape:\n{comp_block}\n\n"
                f"  Root Cause Analysis:\n{root_cause_block}\n\n"
                f"  Evidence from AI Responses:\n{evidence_block}"
            )
            cluster_sections.append(section)

        clusters_block = '\n\n'.join(cluster_sections)

        # ── Build the batched prompt (RULES FIRST, then data) ─────────
        user_prompt = (
            f"Generate SPECIFIC, ACTIONABLE recommendations for {len(clusters)} brand issues.\n\n"
            f"━━━ CRITICAL RULES (read these FIRST) ━━━\n"
            f"- Be SPECIFIC to {brand.name}. No generic marketing advice.\n"
            f"- Every claim must trace to the evidence provided.\n"
            f"- Address the competitive dynamics if competitors are involved.\n"
            f"- Do NOT suggest 'do SEO', 'do PR', 'buy ads'. Suggest WHAT to fix.\n"
            f"- Consider the query intent distribution — 'decide' queries matter most.\n"
            f"- Be conservative — no hallucinated certainty.\n\n"
            f"ROOT CAUSE RULES — your recommendation MUST address the ROOT CAUSE, not the symptom:\n"
            f"- If root cause is 'web_presence': recommend SPECIFIC content to create or update "
            f"(e.g., 'Create a comparison page titled X that covers Y features')\n"
            f"- If root cause is 'competitive_content': recommend SPECIFIC differentiation "
            f"(e.g., 'Publish clinical data showing X advantage over competitor Y')\n"
            f"- If root cause is 'structured_data': recommend SPECIFIC markup or data improvements "
            f"(e.g., 'Add Product schema with X properties to your landing page')\n"
            f"- If root cause is 'category_association': recommend SPECIFIC ways to strengthen "
            f"the brand-category link (e.g., 'Create content targeting the query Z')\n"
            f"- If root cause is 'authority_signals' or 'third_party_validation': recommend "
            f"SPECIFIC credibility actions (e.g., 'Get listed on G2/Capterra', 'Publish a case study with client X')\n"
            f"- Reference the actual metrics (visibility, sentiment, displacement scores) in your rationale\n\n"
            f"━━━ OUTPUT FORMAT ━━━\n"
            f"Return a JSON object with a single key \"recommendations\" containing an array of "
            f"EXACTLY {len(clusters)} recommendation objects, one per cluster, in the SAME ORDER as the clusters below.\n\n"
            f"Each object must have EXACTLY these fields:\n"
            f'{{\n'
            f'  "cluster_key": "Copy the exact Cluster Key from the cluster section (e.g. stage_name::dimension_name)",\n'
            f'  "title": "Short specific title, max 15 words. Mention the brand and the issue.",\n'
            f'  "description": "Detailed recommendation. 3-5 sentences. SPECIFIC to {brand.name}. '
            f'What exactly should they do? Reference the actual evidence and competitor dynamics.",\n'
            f'  "rationale": "Why this matters for AI-driven purchase decisions. '
            f'Connect to the evidence and competitive positioning. 2-3 sentences.",\n'
            f'  "expected_impact": "What will likely change. Be realistic. Reference the score. 1-2 sentences.",\n'
            f'  "effort": "low or medium or high",\n'
            f'  "impact_score": 0.0 to 1.0,\n'
            f'  "confidence": 0.0 to 1.0,\n'
            f'  "evidence_summary": "1-sentence summary of the evidence pattern",\n'
            f'  "competitor_insight": "What competitors are doing differently (if applicable)"\n'
            f'}}\n\n'
            f"━━━ BRAND CONTEXT ━━━\n"
            f"Brand: {brand.name}\n"
            f"Industry: {brand.industry}\n"
            f"Category: {brand.specific_category or 'N/A'}\n"
            f"Target Markets: {', '.join(brand.target_markets) if brand.target_markets else 'N/A'}\n"
            f"Description: {(brand.description or '')[:300]}\n\n"
            f"━━━ OTHER ISSUES ACROSS THE BRAND (for context only) ━━━\n"
            f"{cross_cluster_summary}\n\n"
            f"━━━ CLUSTERS TO ADDRESS ━━━\n\n"
            f"{clusters_block}"
        )

        # Use a mixed system prompt for batches with multiple action types
        action_types = set(c.dominant_action_type for c in clusters)
        if len(action_types) == 1:
            system_prompt = ACTION_TYPE_SYSTEM_PROMPTS.get(
                action_types.pop(), ACTION_TYPE_SYSTEM_PROMPTS['proof']
            )
        else:
            system_prompt = (
                "You are a senior AI visibility and brand positioning strategist. "
                "You diagnose why brands underperform in AI-driven recommendations "
                "and prescribe specific content, technical, and positioning fixes. "
                "Every recommendation must trace to real evidence. Return ONLY valid JSON."
            )

        # Call GPT
        raw = self._call_ai(system_prompt, user_prompt, verbose)
        if raw is None:
            raise ValueError("Batch LLM call returned None")

        # Parse the recommendations array from the response
        raw_recs = raw.get('recommendations', [])
        if not isinstance(raw_recs, list) or len(raw_recs) == 0:
            raise ValueError(f"Expected 'recommendations' array, got: {type(raw_recs)}")

        # Map results back to clusters using cluster_key for robust matching
        # Build a lookup from cluster_key -> cluster (with normalized keys)
        def _normalize_key(k: str) -> str:
            """Normalize cluster_key for fuzzy matching: lowercase, strip, collapse whitespace."""
            return re.sub(r'\s+', ' ', k.strip().lower()).replace(' :: ', '::').replace(' ::', '::').replace(':: ', '::')

        key_to_cluster = {}
        norm_to_original_key = {}
        for c in clusters:
            original = f"{c.stage_name}::{c.dimension_name}"
            normalized = _normalize_key(original)
            key_to_cluster[original] = c
            norm_to_original_key[normalized] = original

        # Build a lookup from cluster_key -> raw_rec
        key_to_raw_rec = {}
        unmatched_recs = []
        for rec in raw_recs:
            rec_key = rec.get('cluster_key', '')
            if not rec_key:
                unmatched_recs.append(rec)
                continue
            # Try exact match first, then normalized match
            if rec_key in key_to_cluster:
                key_to_raw_rec[rec_key] = rec
            else:
                norm_rec_key = _normalize_key(rec_key)
                original_key = norm_to_original_key.get(norm_rec_key)
                if original_key:
                    key_to_raw_rec[original_key] = rec
                else:
                    unmatched_recs.append(rec)

        results = []
        # First pass: match by cluster_key
        matched_clusters = set()
        for cluster_key_val, cluster in key_to_cluster.items():
            if cluster_key_val in key_to_raw_rec:
                result = self._build_recommendation_result(
                    cluster, brand, key_to_raw_rec[cluster_key_val]
                )
                if result:
                    results.append(result)
                matched_clusters.add(cluster_key_val)

        # Fallback: index-based matching for clusters that didn't match by key
        unmatched_cluster_list = [
            c for c in clusters
            if f"{c.stage_name}::{c.dimension_name}" not in matched_clusters
        ]
        if unmatched_cluster_list:
            logger.warning(
                f"Batch key-matching missed {len(unmatched_cluster_list)} clusters, "
                f"falling back to index-based matching"
            )
            for i, cluster in enumerate(unmatched_cluster_list):
                if i < len(unmatched_recs):
                    result = self._build_recommendation_result(
                        cluster, brand, unmatched_recs[i]
                    )
                    if result:
                        results.append(result)
                else:
                    logger.warning(
                        f"No recommendation for cluster: "
                        f"{cluster.stage_name}/{cluster.dimension_name}"
                    )

        return results

    def _build_recommendation_result(
        self,
        cluster: TriggerCluster,
        brand: Brand,
        raw: dict,
    ) -> Optional[dict]:
        """Build a recommendation result dict from parsed AI output and a cluster.
        Shared by both batch and individual code paths."""

        current_score = float(cluster.influence_score.normalized_score) if cluster.influence_score else 50.0

        # Compute urgency — score-driven with weight modifier
        # Primary driver: dimension's current influence score
        if current_score < 40:
            urgency = 'critical'
        elif current_score < 50:
            urgency = 'high'
        elif current_score < 60:
            urgency = 'medium'
        else:
            urgency = 'low'

        # Weight-based boost: high combined weight can bump urgency one level
        avg_intent_mult = sum(
            INTENT_SEVERITY_MULTIPLIER.get(t.intent_type, 1.0)
            for t in cluster.triggers
        ) / max(len(cluster.triggers), 1)
        combined_weight = cluster.stage_weight * cluster.dimension_weight * avg_intent_mult
        if combined_weight >= 0.06 and urgency != 'critical':
            _urgency_order = ['low', 'medium', 'high', 'critical']
            urgency = _urgency_order[min(_urgency_order.index(urgency) + 1, 3)]

        # Override urgency upward if AI thinks impact is very high
        ai_impact = float(raw.get('impact_score', 0.5))
        if ai_impact >= 0.85 and urgency in ('medium', 'low'):
            urgency = 'high'

        # Compute priority score
        confidence = Decimal(str(min(1.0, max(0.0, float(raw.get('confidence', 0.5))))))
        impact = Decimal(str(min(1.0, max(0.0, ai_impact))))
        effort_str = raw.get('effort', 'medium')
        if effort_str not in EFFORT_FACTOR:
            effort_str = 'medium'

        urgency_val = URGENCY_MULTIPLIER[urgency]
        effort_val = EFFORT_FACTOR[effort_str]
        priority = (impact * urgency_val * confidence * effort_val).quantize(
            Decimal('0.0001'), rounding=ROUND_HALF_UP
        )

        # Expected influence shift
        expected_shift = Decimal(str(ai_impact * 15.0)).quantize(
            Decimal('0.01'), rounding=ROUND_HALF_UP
        )

        return {
            'cluster': cluster,
            'title': raw.get('title', f'Address {cluster.dimension_name} in {cluster.stage_name}')[:200],
            'description': raw.get('description', ''),
            'rationale': raw.get('rationale', ''),
            'expected_impact': raw.get('expected_impact', ''),
            'action_type': cluster.dominant_action_type,
            'trigger_type': cluster.dominant_trigger_type,
            'decision_stage': cluster.stage_name,
            'decision_dimension': cluster.dimension_name,
            'dimension_weight': Decimal(str(cluster.dimension_weight)),
            'impact_score': impact,
            'urgency': urgency,
            'effort': effort_str,
            'confidence': confidence,
            'priority_score': priority,
            'current_influence_score': Decimal(str(current_score)),
            'expected_influence_shift': expected_shift,
            'evidence_count': cluster.signal_count,
            'evidence_summary': raw.get('evidence_summary', ''),
            'competitor_insight': raw.get('competitor_insight', ''),
            'intent_distribution': cluster.intent_distribution,
        }

    def _generate_recommendation(
        self,
        cluster: TriggerCluster,
        brand: Brand,
        sampling_run: SamplingRun,
        cross_cluster_summary: str = '',
        verbose: bool = False,
    ) -> Optional[dict]:
        """Generate a specific, evidence-anchored recommendation for one cluster.
        Kept as fallback for single clusters or when batching fails."""

        if verbose:
            print(f"\n    Generating recommendation for: "
                  f"{cluster.stage_name}/{cluster.dimension_name} …")

        # Build evidence block — limit to top 5 signals with shorter excerpts
        evidence_lines = []
        root_cause_counts = defaultdict(int)

        for i, sig in enumerate(cluster.signals[:5], 1):
            spans = sig.evidence_spans or []
            span_text = spans[0].get('text', '')[:150] if spans else ''
            response_excerpt = ''
            if sig.sampling_execution and sig.sampling_execution.response_text:
                response_excerpt = sig.sampling_execution.response_text[:200]

            intent = getattr(sig.prompt, 'intent_type', 'unknown')
            role = getattr(sig.prompt, 'prompt_set_role', 'unknown')

            lines = (
                f"  {i}. Prompt: \"{sig.prompt.text[:150]}\"\n"
                f"     Intent: {intent} | Role: {role}\n"
                f"     AI framed brand as: {sig.framing} / Role: {sig.brand_role} / "
                f"Mentioned: {sig.brand_mentioned}\n"
                f"     Omission: {'YES' if sig.omission_flag else 'no'} / "
                f"Position: {sig.comparative_position} / "
                f"Confidence: {sig.confidence_score}\n"
                f"     Evidence: \"{span_text}\"\n"
                f"     Response excerpt: \"{response_excerpt}\""
            )

            # Attribution chain (from computation engine)
            if sig.attribution_reason:
                lines += f"\n     ROOT CAUSE: {sig.attribution_reason[:200]}"
            if sig.attribution_factors:
                factors_str = ', '.join(
                    f'{f.get("factor", "?")}({f.get("weight", "?")}): {f.get("description", "")[:60]}'
                    for f in sig.attribution_factors[:3]
                )
                lines += f"\n     FACTORS: {factors_str}"

            # Computed metrics (from computation engine metadata)
            computed = (sig.metadata or {}).get('computed_metrics', {})
            if computed:
                lines += (
                    f"\n     METRICS: visibility={computed.get('visibility_score', 'N/A')}, "
                    f"sentiment={computed.get('sentiment_score', 'N/A')}, "
                    f"displacement={computed.get('competitive_displacement', 'N/A')}, "
                    f"rec_strength={computed.get('recommendation_strength', 'N/A')}"
                )

            evidence_lines.append(lines)

            # Track root causes for clustering
            primary_factor = (sig.attribution_factors[0].get('factor', 'unknown')
                              if sig.attribution_factors else 'unknown')
            root_cause_counts[primary_factor] += 1

        # Also count root causes from remaining signals (beyond top 5)
        for sig in cluster.signals[5:]:
            primary_factor = (sig.attribution_factors[0].get('factor', 'unknown')
                              if sig.attribution_factors else 'unknown')
            root_cause_counts[primary_factor] += 1

        evidence_block = '\n'.join(evidence_lines) or '  (No specific signal evidence)'

        # Root cause analysis block
        root_cause_lines = []
        for cause, count in sorted(root_cause_counts.items(), key=lambda x: -x[1]):
            desc = ROOT_CAUSE_DESCRIPTIONS.get(cause, 'Multiple factors contributing')
            root_cause_lines.append(f"  • {cause} ({count} signals): {desc}")
        root_cause_block = '\n'.join(root_cause_lines) if root_cause_lines else '  (No root causes identified)'

        # Competitive intelligence block
        comp_block_lines = []
        for comp_name, intel in cluster.competitor_intel.items():
            contexts = intel.sample_contexts[:2]
            context_str = ' | '.join(f'"{c[:100]}"' for c in contexts) if contexts else 'N/A'
            comp_block_lines.append(
                f"  • {comp_name}: wins={intel.win_count}, "
                f"contexts: {context_str}"
            )
        comp_block = '\n'.join(comp_block_lines) if comp_block_lines else '  (No direct competitors detected)'

        # Current score
        current_score = float(cluster.influence_score.normalized_score) if cluster.influence_score else 50.0

        # Trigger description
        trigger_desc = TRIGGER_DESCRIPTIONS.get(
            cluster.dominant_trigger_type, 'Multiple issues detected.'
        )

        # Intent context
        intent_str = ', '.join(f'{k}: {v}' for k, v in cluster.intent_distribution.items())

        # Build the prompt — CRITICAL RULES and OUTPUT FORMAT come FIRST
        user_prompt = (
            f"Generate a SPECIFIC, ACTIONABLE recommendation for the following brand issue.\n\n"
            f"━━━ CRITICAL RULES (read these FIRST) ━━━\n"
            f"- Be SPECIFIC to {brand.name}. No generic marketing advice.\n"
            f"- Every claim must trace to the evidence provided.\n"
            f"- Address the competitive dynamics if competitors are involved.\n"
            f"- Do NOT suggest 'do SEO', 'do PR', 'buy ads'. Suggest WHAT to fix.\n"
            f"- Consider the query intent distribution — 'decide' queries matter most.\n"
            f"- Be conservative — no hallucinated certainty.\n"
            f"- Primary action type: {cluster.dominant_action_type}\n"
            f"- All trigger types in this cluster: {', '.join(sorted(set(t.trigger_type for t in cluster.triggers)))}\n\n"
            f"ROOT CAUSE RULES — your recommendation MUST address the ROOT CAUSE, not the symptom:\n"
            f"- If root cause is 'web_presence': recommend SPECIFIC content to create or update "
            f"(e.g., 'Create a comparison page titled X that covers Y features')\n"
            f"- If root cause is 'competitive_content': recommend SPECIFIC differentiation "
            f"(e.g., 'Publish clinical data showing X advantage over competitor Y')\n"
            f"- If root cause is 'structured_data': recommend SPECIFIC markup or data improvements "
            f"(e.g., 'Add Product schema with X properties to your landing page')\n"
            f"- If root cause is 'category_association': recommend SPECIFIC ways to strengthen "
            f"the brand-category link (e.g., 'Create content targeting the query Z')\n"
            f"- If root cause is 'authority_signals' or 'third_party_validation': recommend "
            f"SPECIFIC credibility actions (e.g., 'Get listed on G2/Capterra', 'Publish a case study with client X')\n"
            f"- Reference the actual metrics (visibility, sentiment, displacement scores) in your rationale\n\n"
            f"━━━ OUTPUT FORMAT ━━━\n"
            f"Generate a JSON object with EXACTLY these fields:\n"
            f'{{\n'
            f'  "title": "Short specific title, max 15 words. Mention the brand and the issue.",\n'
            f'  "description": "Detailed recommendation. 3-5 sentences. SPECIFIC to {brand.name}. '
            f'What exactly should they do? Reference the actual evidence and competitor dynamics.",\n'
            f'  "rationale": "Why this matters for AI-driven purchase decisions. '
            f'Connect to the evidence and competitive positioning. 2-3 sentences.",\n'
            f'  "expected_impact": "What will likely change. Be realistic. Reference the score. 1-2 sentences.",\n'
            f'  "effort": "low or medium or high",\n'
            f'  "impact_score": 0.0 to 1.0,\n'
            f'  "confidence": 0.0 to 1.0,\n'
            f'  "evidence_summary": "1-sentence summary of the evidence pattern",\n'
            f'  "competitor_insight": "What competitors are doing differently (if applicable)"\n'
            f'}}\n\n'
            f"━━━ BRAND CONTEXT ━━━\n"
            f"Brand: {brand.name}\n"
            f"Industry: {brand.industry}\n"
            f"Category: {brand.specific_category or 'N/A'}\n"
            f"Target Markets: {', '.join(brand.target_markets) if brand.target_markets else 'N/A'}\n"
            f"Description: {(brand.description or '')[:300]}\n\n"
            f"━━━ DECISION CONTEXT ━━━\n"
            f"Decision Stage: {cluster.stage_name} (weight: {cluster.stage_weight:.2f})\n"
            f"Decision Dimension: {cluster.dimension_name} (weight: {cluster.dimension_weight:.4f})\n"
            f"Current Influence Score: {current_score:.1f}/100\n"
            f"Trigger Type: {cluster.dominant_trigger_type}\n"
            f"Trigger: {trigger_desc}\n"
            f"Number of contributing signals: {cluster.signal_count}\n"
            f"Query intent distribution: {intent_str}\n\n"
            f"━━━ COMPETITIVE LANDSCAPE ━━━\n"
            f"{comp_block}\n\n"
            f"━━━ ROOT CAUSE ANALYSIS ━━━\n"
            f"{root_cause_block}\n\n"
            f"━━━ OTHER ISSUES ACROSS THE BRAND (for context only — focus on THIS issue) ━━━\n"
            f"{cross_cluster_summary}\n\n"
            f"━━━ EVIDENCE FROM AI RESPONSES ━━━\n"
            f"{evidence_block}"
        )

        # Use action-type-specific system prompt, or general prompt for mixed-type clusters
        cluster_trigger_types = set(t.trigger_type for t in cluster.triggers)
        cluster_action_types = set(
            TRIGGER_TO_ACTION_TYPE.get(tt, 'proof') for tt in cluster_trigger_types
            if TRIGGER_TO_ACTION_TYPE.get(tt) is not None
        )
        if len(cluster_action_types) <= 1:
            system_prompt = ACTION_TYPE_SYSTEM_PROMPTS.get(
                cluster.dominant_action_type,
                ACTION_TYPE_SYSTEM_PROMPTS['proof']  # fallback
            )
        else:
            # Mixed-type cluster: use general strategist prompt that covers all issue types
            system_prompt = (
                "You are a senior AI visibility and brand positioning strategist. "
                "You diagnose why brands underperform in AI-driven recommendations "
                "and prescribe specific content, technical, and positioning fixes. "
                "Every recommendation must trace to real evidence. Return ONLY valid JSON."
            )

        # Call GPT
        raw = self._call_ai(system_prompt, user_prompt, verbose)
        if raw is None:
            return None

        return self._build_recommendation_result(cluster, brand, raw)

    # ══════════════════════════════════════════════════════════════════════
    # PHASE 4 — DEDUPLICATION + EXPLORATORY INSIGHT MINING
    # ══════════════════════════════════════════════════════════════════════

    def _deduplicate_recommendations(
        self,
        recommendations: List[dict],
        verbose: bool = False,
    ) -> List[dict]:
        """Remove near-duplicate recommendations by comparing titles and dimensions."""
        if len(recommendations) <= 1:
            return recommendations

        seen_dimensions = {}
        unique = []

        for rec in recommendations:
            key = (rec['decision_stage'], rec['decision_dimension'], rec['action_type'])
            if key in seen_dimensions:
                # Keep the one with higher priority score
                existing = seen_dimensions[key]
                if float(rec['priority_score']) > float(existing['priority_score']):
                    unique.remove(existing)
                    unique.append(rec)
                    seen_dimensions[key] = rec
                    if verbose:
                        print(f"    Dedup: Replaced lower-priority rec for "
                              f"{rec['decision_dimension']}")
                else:
                    if verbose:
                        print(f"    Dedup: Skipped duplicate for "
                              f"{rec['decision_dimension']}")
            else:
                seen_dimensions[key] = rec
                unique.append(rec)

        if verbose and len(unique) < len(recommendations):
            print(f"    Dedup: {len(recommendations)} → {len(unique)} recommendations")

        return unique

    def _mine_exploratory_insights(
        self,
        all_signals: List[DecisionSignal],
        brand: Brand,
        verbose: bool = False,
    ) -> List[dict]:
        """Extract narrative intelligence from exploratory and stress signals.
        These are NOT action recommendations — they're pattern observations."""

        exploratory = [
            s for s in all_signals
            if getattr(s.prompt, 'prompt_set_role', '') == 'exploratory'
        ]
        stress = [
            s for s in all_signals
            if getattr(s.prompt, 'prompt_set_role', '') == 'stress'
        ]

        insights = []

        # Exploratory patterns
        if exploratory:
            # Group by framing
            framing_groups: Dict[str, List[DecisionSignal]] = defaultdict(list)
            for sig in exploratory:
                framing_groups[sig.framing].append(sig)

            for framing, sigs in framing_groups.items():
                if len(sigs) >= 2:
                    sample_prompts = [s.prompt.text[:80] for s in sigs[:3]]
                    insights.append({
                        'type': 'exploratory_pattern',
                        'source_role': 'exploratory',
                        'pattern': f"AI consistently frames {brand.name} as '{framing}' "
                                   f"across {len(sigs)} exploratory queries",
                        'signal_count': len(sigs),
                        'sample_queries': sample_prompts,
                    })

        # Stress signal patterns (fear narratives, trust breakdowns)
        if stress:
            omission_stress = [s for s in stress if s.omission_flag]
            negative_stress = [s for s in stress if s.framing in ('negative', 'risk_flagged')]

            if omission_stress:
                insights.append({
                    'type': 'stress_omission',
                    'source_role': 'stress',
                    'pattern': f"{brand.name} is omitted from {len(omission_stress)} "
                               f"panic/worst-case scenarios — potential trust gap",
                    'signal_count': len(omission_stress),
                    'sample_queries': [s.prompt.text[:80] for s in omission_stress[:3]],
                })

            if negative_stress:
                insights.append({
                    'type': 'stress_negative',
                    'source_role': 'stress',
                    'pattern': f"{brand.name} receives negative/risk framing in "
                               f"{len(negative_stress)} edge-case scenarios — "
                               f"fear narrative vulnerability",
                    'signal_count': len(negative_stress),
                    'sample_queries': [s.prompt.text[:80] for s in negative_stress[:3]],
                })

        if verbose and insights:
            print(f"\n  Narrative insights mined: {len(insights)}")
            for ins in insights:
                print(f"    [{ins['type']}] {ins['pattern'][:80]}…")

        return insights

    # ══════════════════════════════════════════════════════════════════════
    # PHASE 5 — ENHANCED EXECUTIVE BRIEF
    # ══════════════════════════════════════════════════════════════════════

    def _generate_executive_brief(
        self,
        recommendations: List[dict],
        brand: Brand,
        overall_score: float,
        competitor_intel: Dict[str, CompetitorIntel],
        narrative_insights: List[dict],
        verbose: bool = False,
        discovery_gap: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Generate a data-rich executive brief with competitive landscape."""

        if not recommendations:
            return f"{brand.name} has no critical AI influence issues at this time."

        action_summary_lines = []
        for rec in recommendations[:10]:
            action_summary_lines.append(
                f"  - [{rec['urgency'].upper()}] {rec['title']} "
                f"(stage: {rec['decision_stage']}, dimension: {rec['decision_dimension']})"
            )
        action_summary = '\n'.join(action_summary_lines)

        critical = sum(1 for r in recommendations if r['urgency'] == 'critical')
        high = sum(1 for r in recommendations if r['urgency'] == 'high')
        quick_wins = sum(1 for r in recommendations if r['effort'] == 'low')

        # Competitive landscape summary
        comp_lines = []
        for name, intel in sorted(
            competitor_intel.items(), key=lambda x: x[1].win_count, reverse=True
        )[:5]:
            comp_lines.append(f"  - {name}: outperforming in {intel.win_count} comparisons")
        comp_summary = '\n'.join(comp_lines) if comp_lines else '  No direct competitor threats detected.'

        # Insight summary
        insight_lines = [ins['pattern'][:100] for ins in narrative_insights[:3]]
        insight_summary = '\n'.join(f'  - {l}' for l in insight_lines) if insight_lines else '  None.'

        # Discovery gap summary
        gap_str = ''
        if discovery_gap:
            gap_str = (
                f"\nDiscovery Gap:\n"
                f"  Brand-specific recognition rate: {discovery_gap['brand_specific_rate']}%"
                f" ({discovery_gap['brand_specific_mentioned']}/{discovery_gap['brand_specific_total']} prompts)\n"
                f"  Generic discovery rate: {discovery_gap['generic_rate']}%"
                f" ({discovery_gap['generic_mentioned']}/{discovery_gap['generic_total']} prompts)\n"
            )

        user_prompt = (
            f"Write a 5-sentence executive brief for {brand.name}'s AI influence action plan.\n\n"
            f"Brand: {brand.name} ({brand.specific_category or brand.industry})\n"
            f"Overall influence score: {overall_score:.1f}/100\n"
            f"Total actions: {len(recommendations)} "
            f"({critical} critical, {high} high priority, {quick_wins} quick wins)\n\n"
            f"Actions:\n{action_summary}\n\n"
            f"Competitive landscape:\n{comp_summary}\n"
            f"{gap_str}\n"
            f"Narrative intelligence:\n{insight_summary}\n\n"
            f"CRITICAL: The overall influence score is EXACTLY {overall_score:.1f}/100. "
            f"Use this exact number. Do not round or change it.\n\n"
            f"Write exactly 5 sentences:\n"
            f"1. Current state of AI influence — MUST include the exact score {overall_score:.1f}/100 "
            f"AND the discovery gap if provided (brand-specific vs generic recognition rates)\n"
            f"2. Biggest problem areas (be specific about stages/dimensions)\n"
            f"3. Competitive positioning summary\n"
            f"4. Quick wins available (reference low-effort high-impact actions)\n"
            f"5. Strategic priority recommendation\n\n"
            f"Be direct, specific, and data-driven. No fluff. No jargon."
        )

        system_prompt = (
            "You are a senior brand strategist writing an executive brief. "
            "Be concise, specific, and direct. Return ONLY the 5 sentences, "
            "no JSON, no headers, no bullet points."
        )

        brief = self._call_ai_text(system_prompt, user_prompt, verbose)
        if not brief:
            gap_sentence = ''
            if discovery_gap:
                gap_sentence = (
                    f" When asked directly, AI mentions {brand.name} "
                    f"{discovery_gap['brand_specific_rate']}% of the time, "
                    f"but in generic category queries, only {discovery_gap['generic_rate']}%."
                )
            brief = (
                f"{brand.name}'s AI influence score is {overall_score:.1f}/100 "
                f"with {len(recommendations)} recommended actions.{gap_sentence} "
                f"There are {critical} critical issues requiring immediate attention. "
                f"{quick_wins} quick-win opportunities are available for fast impact. "
                f"Addressing the top recommendations could significantly improve "
                f"AI-driven decision influence."
            )

        return brief

    @staticmethod
    def _compute_discovery_gap(
        signals: List[DecisionSignal],
        brand: Brand,
    ) -> Optional[Dict[str, Any]]:
        """Compute brand-specific vs generic discovery rates from signals."""
        generic = [s for s in signals if getattr(s.prompt, 'prompt_type', '') == 'generic']
        brand_specific = [s for s in signals if getattr(s.prompt, 'prompt_type', '') == 'brand_specific']

        if not generic and not brand_specific:
            return None

        generic_mentioned = sum(1 for s in generic if s.brand_mentioned in ('mentioned', 'implicitly_referenced'))
        bs_mentioned = sum(1 for s in brand_specific if s.brand_mentioned in ('mentioned', 'implicitly_referenced'))

        return {
            'generic_total': len(generic),
            'generic_mentioned': generic_mentioned,
            'generic_rate': round(generic_mentioned / len(generic) * 100) if generic else 0,
            'brand_specific_total': len(brand_specific),
            'brand_specific_mentioned': bs_mentioned,
            'brand_specific_rate': round(bs_mentioned / len(brand_specific) * 100) if brand_specific else 0,
        }

    # ══════════════════════════════════════════════════════════════════════
    # PHASE 6 — PERSISTENCE
    # ══════════════════════════════════════════════════════════════════════

    @transaction.atomic
    def _persist(
        self,
        sampling_run: SamplingRun,
        brand: Brand,
        recommendations: List[dict],
        executive_brief: str,
        overall_score: float,
        narrative_insights: List[dict],
        verbose: bool = False,
    ) -> ActionPlan:
        """Store the action plan, recommendations, and evidence atomically."""

        # Delete existing plan for this run + brand (idempotent)
        ActionPlan.objects.filter(sampling_run=sampling_run, brand=brand).delete()

        counts = {
            'critical': sum(1 for r in recommendations if r['urgency'] == 'critical'),
            'high': sum(1 for r in recommendations if r['urgency'] == 'high'),
            'medium': sum(1 for r in recommendations if r['urgency'] == 'medium'),
            'low': sum(1 for r in recommendations if r['urgency'] == 'low'),
        }

        plan = ActionPlan.objects.create(
            sampling_run=sampling_run,
            brand=brand,
            decision_space=sampling_run.decision_space,
            executive_brief=executive_brief,
            brand_influence_score=Decimal(str(overall_score)),
            total_actions=len(recommendations),
            critical_count=counts['critical'],
            high_count=counts['high'],
            medium_count=counts['medium'],
            low_count=counts['low'],
            generation_model=PRIMARY_MODEL,
            generation_cost_usd=self._total_cost,
            metadata={
                'trigger_type_distribution': _count_by_key(recommendations, 'trigger_type'),
                'action_type_distribution': _count_by_key(recommendations, 'action_type'),
                'narrative_insights': narrative_insights,
                'engine_version': 'v2',
            },
        )

        for rec in recommendations:
            action_obj = ActionRecommendation.objects.create(
                action_plan=plan,
                action_type=rec['action_type'],
                trigger_type=rec['trigger_type'],
                title=rec['title'],
                description=rec['description'],
                rationale=rec['rationale'],
                expected_impact=rec['expected_impact'],
                decision_stage=rec['decision_stage'],
                decision_dimension=rec['decision_dimension'],
                dimension_weight=rec['dimension_weight'],
                impact_score=rec['impact_score'],
                urgency=rec['urgency'],
                effort=rec['effort'],
                confidence=rec['confidence'],
                priority_score=rec['priority_score'],
                current_influence_score=rec['current_influence_score'],
                expected_influence_shift=rec['expected_influence_shift'],
                evidence_count=rec['evidence_count'],
                evidence_summary=rec['evidence_summary'],
                metadata={
                    'competitor_insight': rec.get('competitor_insight', ''),
                    'intent_distribution': rec.get('intent_distribution', {}),
                },
            )

            # Collect evidence objects for bulk creation
            cluster: TriggerCluster = rec['cluster']
            evidence_list = []
            for sig in cluster.signals:
                response_excerpt = ''
                if sig.sampling_execution and sig.sampling_execution.response_text:
                    response_excerpt = sig.sampling_execution.response_text[:200]

                spans = sig.evidence_spans or []
                evidence_text = '; '.join(
                    s.get('text', '')[:200] for s in spans[:3]
                ) if spans else ''

                matching_driver = None
                for d in cluster.drivers:
                    if d.signal_id == sig.id:
                        matching_driver = d
                        break

                evidence_list.append(ActionEvidence(
                    action=action_obj,
                    signal=sig,
                    influence_driver=matching_driver,
                    prompt_text=sig.prompt.text,
                    response_excerpt=response_excerpt,
                    evidence_text=evidence_text,
                    framing=sig.framing,
                    brand_role=sig.brand_role,
                    brand_mentioned=sig.brand_mentioned,
                    omission_flag=sig.omission_flag,
                    confidence_score=sig.confidence_score,
                ))
            if evidence_list:
                ActionEvidence.objects.bulk_create(evidence_list)

        if verbose:
            print(f"    Persisted plan {plan.id} with {len(recommendations)} actions")

        return plan

    # ══════════════════════════════════════════════════════════════════════
    # AI CALL HELPERS
    # ══════════════════════════════════════════════════════════════════════

    def _call_ai(self, system_prompt: str, user_prompt: str, verbose: bool = False) -> Optional[dict]:
        """Call GPT and return parsed JSON. Falls back to secondary model."""
        for model in [PRIMARY_MODEL, FALLBACK_MODEL]:
            try:
                if verbose:
                    print(f"      Calling {model}…")

                response = self.client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    max_completion_tokens=MAX_COMPLETION_TOKENS,
                    response_format={"type": "json_object"},
                )

                content = response.choices[0].message.content if response.choices else None
                if not content or not content.strip():
                    if verbose:
                        print(f"      ⚠  Empty response from {model}")
                    continue

                # Track cost
                usage = response.usage
                if usage:
                    pricing = MODEL_PRICING.get(model, MODEL_PRICING[FALLBACK_MODEL])
                    cost = Decimal(str(
                        (usage.prompt_tokens * pricing['input'] / 1_000_000)
                        + (usage.completion_tokens * pricing['output'] / 1_000_000)
                    ))
                    with self._cost_lock:
                        self._total_cost += cost

                parsed = self._parse_json(content.strip())
                if verbose:
                    print(f"      ✓ Success with {model}")
                return parsed
            except Exception as e:
                logger.warning(f"AI call failed with {model}: {e}")
                if verbose:
                    print(f"      ⚠  {model} failed: {str(e)[:100]}")
                continue

        return None

    def _call_ai_text(self, system_prompt: str, user_prompt: str, verbose: bool = False) -> Optional[str]:
        """Call GPT and return plain text."""
        for model in [PRIMARY_MODEL, FALLBACK_MODEL]:
            try:
                response = self.client.chat.completions.create(
                    model=model,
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
                        pricing = MODEL_PRICING.get(model, MODEL_PRICING[FALLBACK_MODEL])
                        cost = Decimal(str(
                            (usage.prompt_tokens * pricing['input'] / 1_000_000)
                            + (usage.completion_tokens * pricing['output'] / 1_000_000)
                        ))
                        with self._cost_lock:
                            self._total_cost += cost
                    return content.strip()
            except Exception as e:
                logger.warning(f"AI text call failed with {model}: {e}")
                continue
        return None

    @staticmethod
    def _parse_json(content: str) -> dict:
        """Parse JSON with fallback to extraction.

        Delegates to the shared string-aware parser. Raises ValueError
        when the text cannot be parsed (preserving the original contract).
        """
        from app.shared.json_parser import parse_llm_json
        result = parse_llm_json(content, expected_type=dict)
        if result is None and content and content.strip():
            raise ValueError(f"Cannot parse JSON: {content[:200]}...")
        return result


# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
# MODULE-LEVEL HELPERS
# ━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

def _stage_weight(stage_name: str) -> float:
    """Look up stage weight by name (case-insensitive fuzzy match)."""
    name = stage_name.lower().strip()
    if name in DEFAULT_STAGE_WEIGHTS:
        return DEFAULT_STAGE_WEIGHTS[name]
    for key, weight in DEFAULT_STAGE_WEIGHTS.items():
        if key in name or name in key:
            return weight
    return 0.20


def _severity_from_weights(stage_weight: float, dimension_weight: float) -> str:
    """Derive severity from the combined weight of stage * dimension."""
    combined = stage_weight * dimension_weight
    if combined >= 0.06:
        return 'critical'
    elif combined >= 0.04:
        return 'high'
    elif combined >= 0.02:
        return 'medium'
    return 'low'


def _boost_severity(base_severity: str, intent_multiplier: float) -> str:
    """Boost severity level based on intent multiplier.
    A 'decide' prompt (1.5×) can push 'medium' → 'high', etc."""
    if intent_multiplier <= 1.0:
        return base_severity

    order = ['low', 'medium', 'high', 'critical']
    idx = order.index(base_severity) if base_severity in order else 0

    # intent_multiplier ≥ 1.3 → bump one level up
    if intent_multiplier >= 1.3 and idx < len(order) - 1:
        return order[idx + 1]

    return base_severity


def _count_by_key(items: list, key: str) -> dict:
    """Count occurrences of a key value in a list of dicts."""
    counts: Dict[str, int] = {}
    for item in items:
        val = item.get(key, 'unknown')
        counts[val] = counts.get(val, 0) + 1
    return counts
