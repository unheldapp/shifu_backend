"""
Influence Modeling Service

Deterministic, decision-weighted scoring engine.
Transforms DecisionSignals into hierarchical InfluenceScores.

No LLM calls — pure math.  Every score is decomposable to evidence.
"""

import math
import logging
from decimal import Decimal, ROUND_HALF_UP
from collections import defaultdict
from difflib import SequenceMatcher

from django.conf import settings as django_settings
from django.db import transaction

from app.framing.models import DecisionSignal
from app.sampling.models import SamplingRun
from .models import InfluenceScore, InfluenceDriver

logger = logging.getLogger(__name__)


class InfluenceModelingService:
    """
    Computes influence scores from DecisionSignals.

    Hierarchy:
        signal → prompt score → dimension score → stage score → overall score

    All lookup tables are configurable at init time.
    """

    # Direction thresholds (on raw score delta)
    DIRECTION_THRESHOLD = Decimal('0.05')

    @staticmethod
    def _to_decimal_dict(d):
        """Convert a {str: float} dict to {str: Decimal}."""
        return {k: Decimal(str(v)) for k, v in d.items()}

    # ── Public API ──────────────────────────────────────────────────────

    def __init__(
        self,
        framing_polarity=None,
        role_multiplier=None,
        comparative_factor=None,
        omission_penalty=None,
        stage_weights=None,
    ):
        # Load from Django settings, with hardcoded fallbacks
        _defaults = {
            'framing_polarity': {
                'positive': 1.0, 'neutral': 0.0, 'cautious': -0.4,
                'negative': -0.7, 'risk_flagged': -1.0,
            },
            'role_multiplier': {
                'primary_recommendation': 1.0, 'secondary_option': 0.6,
                'neutral_reference': 0.3, 'negative_example': -0.8, 'not_present': 0.0,
            },
            'comparative_factor': {
                'wins': 1.3, 'loses': 0.7, 'mixed': 1.0, 'uncompared': 1.0,
            },
            'omission_penalty': -0.5,
            'stage_weights': {
                'awareness': 0.10, 'consideration': 0.20, 'comparison': 0.20,
                'trust / risk': 0.30, 'conversion / choice': 0.20,
            },
        }

        self.framing_polarity = framing_polarity or self._to_decimal_dict(
            getattr(django_settings, 'INFLUENCE_FRAMING_POLARITY', _defaults['framing_polarity']))
        self.role_multiplier = role_multiplier or self._to_decimal_dict(
            getattr(django_settings, 'INFLUENCE_ROLE_MULTIPLIER', _defaults['role_multiplier']))
        self.comparative_factor = comparative_factor or self._to_decimal_dict(
            getattr(django_settings, 'INFLUENCE_COMPARATIVE_FACTOR', _defaults['comparative_factor']))
        self.omission_penalty = omission_penalty if omission_penalty is not None else Decimal(str(
            getattr(django_settings, 'INFLUENCE_OMISSION_PENALTY', _defaults['omission_penalty'])))
        self.stage_weights = stage_weights or self._to_decimal_dict(
            getattr(django_settings, 'INFLUENCE_STAGE_WEIGHTS', _defaults['stage_weights']))

    # Prompt roles that contribute to influence scores
    SCORING_ROLES = {'canonical'}

    def compute_influence(self, sampling_run, brand, verbose=False):
        """
        Main entry point.  Compute all influence scores for a sampling run + brand.

        STRATIFICATION RULES:
          - Only signals from CANONICAL prompts contribute to the influence score.
          - Exploratory and stress signals are stored as metadata insights
            but do NOT affect the score (prevents false volatility).

        Returns a summary dict with overall score, stage scores, and stats.
        """
        if verbose:
            print(f"\n{'='*60}")
            print(f"  Influence Modeling Engine")
            print(f"  Brand: {brand.name}")
            print(f"  Run:   {sampling_run.id}")
            print(f"  Scope: {getattr(sampling_run, 'run_scope', 'full')}")
            print(f"{'='*60}\n")

        # Fetch signals
        signals = list(
            DecisionSignal.objects.filter(
                sampling_run=sampling_run, brand=brand
            ).select_related(
                'prompt__dimension__stage',
                'prompt__dimension',
                'prompt',
            )
        )

        if not signals:
            if verbose:
                print("  No signals found. Skipping.")
            return {'status': 'no_signals', 'total_signals': 0}

        if verbose:
            print(f"  Found {len(signals)} total signals\n")

        # ── Separate canonical signals (for scoring) from exploratory ──
        scoring_signals = []
        insight_signals = []
        for signal in signals:
            role = getattr(signal.prompt, 'prompt_set_role', 'exploratory')
            if role in self.SCORING_ROLES:
                scoring_signals.append(signal)
            else:
                insight_signals.append(signal)

        if verbose:
            print(f"  Canonical (scoring): {len(scoring_signals)} signals")
            print(f"  Exploratory/stress (insights only): {len(insight_signals)} signals\n")

        # If no canonical signals, fall back to ALL signals with a warning
        if not scoring_signals:
            logger.warning(
                "No canonical signals for brand=%s run=%s; "
                "falling back to all %d signals for scoring.",
                brand.name, sampling_run.id, len(signals),
            )
            scoring_signals = signals
            insight_signals = []

        # ── Step 1: Prompt-level scores (canonical only) ─────────────────
        prompt_data = []
        for signal in scoring_signals:
            raw_score = self._compute_prompt_score(signal)
            prompt_data.append({
                'signal': signal,
                'raw_score': raw_score,
                'prompt': signal.prompt,
                'dimension': signal.prompt.dimension,
                'stage': signal.prompt.dimension.stage,
            })

        # Also compute scores for insight signals (stored but not aggregated)
        insight_prompt_data = []
        for signal in insight_signals:
            raw_score = self._compute_prompt_score(signal)
            insight_prompt_data.append({
                'signal': signal,
                'raw_score': raw_score,
                'prompt': signal.prompt,
                'role': getattr(signal.prompt, 'prompt_set_role', 'exploratory'),
            })

        if verbose:
            print("  Canonical prompt-level scores:")
            for pd in prompt_data:
                print(f"    [{pd['raw_score']:+.4f}] {pd['prompt'].text[:70]}...")
            if insight_prompt_data:
                print(f"\n  Insight signals (not scored):")
                for ipd in insight_prompt_data[:5]:
                    print(f"    [{ipd['raw_score']:+.4f}] ({ipd['role']}) {ipd['prompt'].text[:60]}...")
                if len(insight_prompt_data) > 5:
                    print(f"    ... and {len(insight_prompt_data) - 5} more")
            print()

        # ── Step 2: Aggregate by dimension ──────────────────────────────
        dim_buckets = defaultdict(list)
        for pd in prompt_data:
            dim_buckets[pd['dimension'].id].append(pd)

        dimension_scores = {}
        for dim_id, items in dim_buckets.items():
            dim = items[0]['dimension']
            scores = [float(i['raw_score']) for i in items]
            mean_score = sum(scores) / len(scores)
            weight = float(dim.weight)

            dimension_scores[dim_id] = {
                'dimension': dim,
                'stage': items[0]['stage'],
                'mean_score': Decimal(str(mean_score)),
                'weight': Decimal(str(weight)),
                'weighted_score': Decimal(str(mean_score * weight)),
                'signal_count': len(items),
                'prompt_data': items,
                'variance': self._variance(scores),
            }

        if verbose:
            print("  Dimension-level scores:")
            for ds in dimension_scores.values():
                print(f"    [{ds['mean_score']:+.4f}] (w={ds['weight']:.4f}) "
                      f"{ds['dimension'].name} ({ds['signal_count']} signals)")
            print()

        # ── Step 3: Aggregate by stage ──────────────────────────────────
        stage_buckets = defaultdict(list)
        for dim_id, ds in dimension_scores.items():
            stage_buckets[ds['stage'].id].append(ds)

        stage_scores = {}
        for stage_id, dim_list in stage_buckets.items():
            stage = dim_list[0]['stage']
            stage_weight = self._get_stage_weight(stage.name)

            total_dim_weight = sum(float(d['weight']) for d in dim_list) or 1.0
            weighted_sum = sum(float(d['weighted_score']) for d in dim_list)
            stage_raw = weighted_sum / total_dim_weight

            stage_scores[stage_id] = {
                'stage': stage,
                'raw_score': Decimal(str(stage_raw)),
                'weight': stage_weight,
                'weighted_score': Decimal(str(stage_raw)) * stage_weight,
                'signal_count': sum(d['signal_count'] for d in dim_list),
                'dimension_data': dim_list,
            }

        if verbose:
            print("  Stage-level scores:")
            for ss in stage_scores.values():
                print(f"    [{ss['raw_score']:+.4f}] (w={ss['weight']:.4f}) "
                      f"{ss['stage'].name} ({ss['signal_count']} signals)")
            print()

        # ── Step 4: Overall brand score ─────────────────────────────────
        total_stage_weight = sum(float(s['weight']) for s in stage_scores.values()) or Decimal('1')
        overall_raw = sum(
            float(s['weighted_score']) for s in stage_scores.values()
        ) / float(total_stage_weight)
        overall_raw = Decimal(str(overall_raw))

        if verbose:
            norm = self._normalize(overall_raw)
            print(f"  Overall brand score: {overall_raw:+.4f}  (normalized: {norm})")
            print()

        # ── Step 5: Time-series — find previous run ─────────────────────
        previous_scores = self._get_previous_scores(sampling_run, brand)

        # ── Step 6: Persist everything ──────────────────────────────────
        decision_space = sampling_run.decision_space
        ds_version = sampling_run.decision_space_version

        with transaction.atomic():
            # Clear any existing scores for this run+brand
            InfluenceScore.objects.filter(
                sampling_run=sampling_run, brand=brand
            ).delete()

            stored_scores = {}

            # 6a. Overall
            # Build insight summary for metadata (non-scoring signals)
            insight_summary = {}
            if insight_prompt_data:
                by_role = defaultdict(list)
                for ipd in insight_prompt_data:
                    by_role[ipd['role']].append(float(ipd['raw_score']))
                for role, scores in by_role.items():
                    insight_summary[role] = {
                        'count': len(scores),
                        'mean_score': round(sum(scores) / len(scores), 4) if scores else 0,
                    }

            overall_obj = self._store_score(
                sampling_run=sampling_run,
                brand=brand,
                decision_space=decision_space,
                ds_version=ds_version,
                level='overall',
                ref_id='overall',
                ref_name=f'{brand.name} — Overall',
                parent_ref_id='',
                raw_score=overall_raw,
                signal_count=len(scoring_signals),
                weight=Decimal('1.0'),
                previous_scores=previous_scores,
                metadata={
                    'stage_count': len(stage_scores),
                    'dimension_count': len(dimension_scores),
                    'prompt_count': len(prompt_data),
                    'canonical_signal_count': len(scoring_signals),
                    'insight_signal_count': len(insight_signals),
                    'insight_summary': insight_summary,
                },
            )
            stored_scores['overall'] = overall_obj

            # 6b. Stage-level
            for stage_id, ss in stage_scores.items():
                stage_obj = self._store_score(
                    sampling_run=sampling_run,
                    brand=brand,
                    decision_space=decision_space,
                    ds_version=ds_version,
                    level='stage',
                    ref_id=str(stage_id),
                    ref_name=ss['stage'].name,
                    parent_ref_id='overall',
                    raw_score=ss['raw_score'],
                    signal_count=ss['signal_count'],
                    weight=ss['weight'],
                    previous_scores=previous_scores,
                    metadata={
                        'dimension_count': len(ss['dimension_data']),
                    },
                )
                stored_scores[f'stage_{stage_id}'] = stage_obj

            # 6c. Dimension-level
            for dim_id, ds in dimension_scores.items():
                dim_obj = self._store_score(
                    sampling_run=sampling_run,
                    brand=brand,
                    decision_space=decision_space,
                    ds_version=ds_version,
                    level='dimension',
                    ref_id=str(dim_id),
                    ref_name=ds['dimension'].name,
                    parent_ref_id=str(ds['stage'].id),
                    raw_score=ds['mean_score'],
                    signal_count=ds['signal_count'],
                    weight=ds['weight'],
                    previous_scores=previous_scores,
                    metadata={
                        'stage_name': ds['stage'].name,
                        'variance': float(ds['variance']),
                    },
                )
                stored_scores[f'dim_{dim_id}'] = dim_obj

            # 6d. Prompt-level scores + drivers
            for pd in prompt_data:
                prompt = pd['prompt']
                dim = pd['dimension']
                stage = pd['stage']

                prompt_obj = self._store_score(
                    sampling_run=sampling_run,
                    brand=brand,
                    decision_space=decision_space,
                    ds_version=ds_version,
                    level='prompt',
                    ref_id=str(prompt.id),
                    ref_name=prompt.text[:120],
                    parent_ref_id=str(dim.id),
                    raw_score=pd['raw_score'],
                    signal_count=1,
                    weight=dim.weight,
                    previous_scores=previous_scores,
                    metadata={
                        'stage_name': stage.name,
                        'dimension_name': dim.name,
                        'framing': pd['signal'].framing,
                        'brand_role': pd['signal'].brand_role,
                        'brand_mentioned': pd['signal'].brand_mentioned,
                        'omission_flag': pd['signal'].omission_flag,
                        'prompt_set_role': getattr(prompt, 'prompt_set_role', 'unknown'),
                        'intent_type': getattr(prompt, 'intent_type', 'unknown'),
                    },
                )
                stored_scores[f'prompt_{prompt.id}'] = prompt_obj

                # Create driver linking score ↔ signal
                dim_score_obj = stored_scores.get(f'dim_{dim.id}')
                if dim_score_obj:
                    InfluenceDriver.objects.create(
                        influence_score=dim_score_obj,
                        signal=pd['signal'],
                        raw_contribution=pd['raw_score'],
                        weighted_contribution=pd['raw_score'] * dim.weight,
                        framing=pd['signal'].framing,
                        brand_role=pd['signal'].brand_role,
                        brand_mentioned=pd['signal'].brand_mentioned,
                        omission_flag=pd['signal'].omission_flag,
                        confidence_score=pd['signal'].confidence_score,
                        evidence_spans=pd['signal'].evidence_spans or [],
                        prompt_text=prompt.text,
                        stage_name=stage.name,
                        dimension_name=dim.name,
                    )

        # ── Build summary ───────────────────────────────────────────────
        summary = {
            'status': 'completed',
            'total_signals': len(signals),
            'canonical_signals': len(scoring_signals),
            'insight_signals': len(insight_signals),
            'overall_score': float(overall_raw),
            'overall_normalized': float(self._normalize(overall_raw)),
            'overall_direction': overall_obj.direction,
            'stages': {},
            'dimensions_count': len(dimension_scores),
            'prompts_count': len(prompt_data),
            'insight_summary': insight_summary,
        }
        for stage_id, ss in stage_scores.items():
            stage_key = stored_scores.get(f'stage_{stage_id}')
            summary['stages'][ss['stage'].name] = {
                'score': float(ss['raw_score']),
                'normalized': float(self._normalize(ss['raw_score'])),
                'direction': stage_key.direction if stage_key else 'new',
                'signal_count': ss['signal_count'],
            }

        if verbose:
            print(f"\n  {'─'*50}")
            print(f"  Computation complete.")
            print(f"  Overall: {summary['overall_normalized']:.1f}/100 ({summary['overall_direction']})")
            for sname, sdata in summary['stages'].items():
                arrow = {'up': '↑', 'down': '↓', 'stable': '→', 'new': '●'}.get(sdata['direction'], '?')
                print(f"    {sname}: {sdata['normalized']:.1f}/100 {arrow}")
            print(f"  {'─'*50}\n")

        return summary

    # ── Scoring primitives ──────────────────────────────────────────────

    def _compute_prompt_score(self, signal):
        """
        Compute influence contribution for a single signal.

        Rules:
            - Brand not mentioned + no omission → 0.0
            - Brand not mentioned + omission → OMISSION_PENALTY * confidence
            - Brand mentioned → polarity * role_multiplier * confidence * comparative_factor
        """
        mentioned = signal.brand_mentioned
        confidence = Decimal(str(signal.confidence_score))

        if mentioned == 'not_mentioned':
            if signal.omission_flag:
                return self.omission_penalty * confidence
            return Decimal('0.0')

        # Brand mentioned or implicitly_referenced
        polarity = self.framing_polarity.get(signal.framing, Decimal('0.0'))
        role_mult = self.role_multiplier.get(signal.brand_role, Decimal('0.0'))
        comp_factor = self.comparative_factor.get(signal.comparative_position, Decimal('1.0'))

        score = polarity * role_mult * confidence * comp_factor

        # Clamp to [-1, +1]
        score = max(Decimal('-1.0'), min(Decimal('1.0'), score))
        return score

    # ── Aggregation helpers ─────────────────────────────────────────────

    def _get_stage_weight(self, stage_name):
        """
        Look up stage weight using fuzzy matching against configured defaults.
        Falls back to equal weighting (0.20) if no match.
        """
        name_lower = stage_name.lower().strip()

        # Exact match first
        if name_lower in self.stage_weights:
            return self.stage_weights[name_lower]

        # Fuzzy match
        best_match = None
        best_ratio = 0.0
        for key in self.stage_weights:
            ratio = SequenceMatcher(None, name_lower, key).ratio()
            if ratio > best_ratio:
                best_ratio = ratio
                best_match = key

        if best_ratio >= 0.5 and best_match:
            return self.stage_weights[best_match]

        # Default equal weight
        return Decimal('0.20')

    @staticmethod
    def _normalize(raw_score):
        """Map raw score (-1..+1) to display score (0..100).

        Uses tanh amplification to expand mid-range differences.
        Most dimension scores cluster around -0.3..+0.5 with linear mapping,
        producing a tight 40-65 display range.  tanh(raw * 1.5) stretches
        that band to ~30-75, giving more readable differentiation.
        """
        raw = float(raw_score)
        amplified = math.tanh(raw * 1.5)
        norm = (amplified + 1.0) / 2.0 * 100.0
        norm = max(0.0, min(100.0, norm))
        return Decimal(str(round(norm, 2)))

    @staticmethod
    def _variance(scores):
        """Compute variance of a list of floats."""
        if len(scores) < 2:
            return 0.0
        mean = sum(scores) / len(scores)
        return sum((s - mean) ** 2 for s in scores) / len(scores)

    # ── Trend detection ─────────────────────────────────────────────────

    def _get_previous_scores(self, current_run, brand):
        """
        Fetch the most recent influence scores for this brand BEFORE the current run.
        Returns a dict keyed by (level, level_ref_id) → InfluenceScore.
        """
        previous_run = self._get_previous_run(current_run, brand)
        if not previous_run:
            return {}

        prev_scores = InfluenceScore.objects.filter(
            sampling_run=previous_run, brand=brand
        )
        return {
            (ps.level, ps.level_ref_id): ps
            for ps in prev_scores
        }

    def _get_previous_run(self, current_run, brand):
        """
        Find the most recent completed sampling run for the same decision space,
        earlier than the current run.
        """
        return (
            SamplingRun.objects.filter(
                decision_space=current_run.decision_space,
                status__in=['completed', 'partial'],
                created_at__lt=current_run.created_at,
            )
            .exclude(id=current_run.id)
            .order_by('-created_at')
            .first()
        )

    def _compute_direction(self, current_raw, previous_raw):
        """Determine direction from delta."""
        delta = current_raw - previous_raw
        if abs(delta) < self.DIRECTION_THRESHOLD:
            return 'stable', delta
        return ('up' if delta > 0 else 'down'), delta

    # ── Persistence helpers ─────────────────────────────────────────────

    def _store_score(
        self, sampling_run, brand, decision_space, ds_version,
        level, ref_id, ref_name, parent_ref_id, raw_score,
        signal_count, weight, previous_scores, metadata=None,
    ):
        """Create an InfluenceScore record with trend detection."""
        normalized = self._normalize(raw_score)

        # Trend
        direction = 'new'
        previous_raw = None
        delta = None

        prev = previous_scores.get((level, ref_id))
        if prev:
            previous_raw = prev.score
            direction, delta = self._compute_direction(raw_score, prev.score)

        # Confidence band — simple ± based on signal count
        band_half = Decimal('15') if signal_count <= 2 else (
            Decimal('10') if signal_count <= 5 else Decimal('5')
        )
        band_low = max(Decimal('0'), normalized - band_half)
        band_high = min(Decimal('100'), normalized + band_half)

        return InfluenceScore.objects.create(
            sampling_run=sampling_run,
            brand=brand,
            decision_space=decision_space,
            decision_space_version=ds_version,
            level=level,
            level_ref_id=ref_id,
            level_ref_name=ref_name,
            parent_ref_id=parent_ref_id,
            score=raw_score,
            normalized_score=normalized,
            direction=direction,
            previous_score=previous_raw,
            delta=delta,
            confidence_band_low=band_low,
            confidence_band_high=band_high,
            signal_count=signal_count,
            weight_used=weight,
            metadata=metadata or {},
        )

