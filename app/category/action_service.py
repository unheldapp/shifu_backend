"""
Category Action Service — closes the action-outcome loop.

Analyzes a brand's position within a category, identifies gaps and
opportunities relative to category leaders, generates actionable
recommendations via LLM, and tracks whether those recommendations
moved the needle over time.

Architecture:
  - Gap analysis is pure computation (no LLM)
  - Recommendation generation uses gpt-4o-mini with structured JSON output
  - Outcome tracking is pure computation (metric deltas between scans)
  - Trajectory is a simple time-series query

LLM is ONLY used in generate_recommendations (via _call_llm).
Everything else is deterministic.
"""

import json
import logging
import re
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from django.conf import settings

from app.category.models import (
    CategoryBrandIndex,
    CategoryProfile,
    CategoryScan,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

STAGES = ['awareness', 'consideration', 'comparison', 'trust_risk', 'conversion']

PRIORITY_ORDER = {'high': 0, 'medium': 1, 'low': 2}

# Weights for computing the overall improvement_score from metric deltas.
# Mention rate and SOV are the primary levers; sentiment and FMS are secondary.
IMPROVEMENT_WEIGHTS = {
    'mention_rate': Decimal('0.30'),
    'first_mention_share': Decimal('0.25'),
    'share_of_voice': Decimal('0.25'),
    'sentiment': Decimal('0.20'),
}


class CategoryActionService:
    """
    Generates category-level action recommendations for a brand and
    tracks outcomes across scans.

    Usage:
        svc = CategoryActionService()

        # Generate recommendations from a completed scan
        recs = svc.generate_recommendations(scan, 'BrandX', top_n=5)

        # Track outcome between two scans
        outcome = svc.track_outcome(current_scan, baseline_scan, 'BrandX')

        # Get brand trajectory across scans
        trajectory = svc.get_brand_trajectory(category, 'BrandX', limit=10)
    """

    def __init__(self):
        self._client = None  # lazy OpenAI client

    # ------------------------------------------------------------------
    # Lazy OpenAI client
    # ------------------------------------------------------------------

    @property
    def client(self):
        """Lazy OpenAI client initialization."""
        if self._client is None:
            from openai import OpenAI
            self._client = OpenAI(api_key=settings.OPENAI_API_KEY)
        return self._client

    # ==================================================================
    # 1. generate_recommendations
    # ==================================================================

    def generate_recommendations(
        self,
        scan: CategoryScan,
        brand_name: str,
        top_n: int = 5,
    ) -> List[dict]:
        """
        Generate actionable recommendations for a brand based on a
        completed category scan.

        Steps:
            1. Load the brand's CategoryBrandIndex for this scan
            2. Load all brand indices to compare against category leaders
            3. Run computational gap analysis
            4. Build an LLM prompt with gap context
            5. Call LLM for structured JSON recommendations
            6. Parse, validate, sort by priority, and return top_n

        Args:
            scan: A completed CategoryScan instance.
            brand_name: The brand to generate recommendations for.
            top_n: Maximum number of recommendations to return.

        Returns:
            List of recommendation dicts sorted by priority (high first).
            Empty list if the brand is not found in the scan or on LLM error.
        """
        # Load brand index (case-insensitive)
        brand_index = self._get_brand_index(scan, brand_name)
        if brand_index is None:
            logger.warning(
                "Brand '%s' not found in scan %s — cannot generate recommendations",
                brand_name, scan.id,
            )
            return []

        # Load all brand indices for this scan (for comparative analysis)
        all_indices = list(
            CategoryBrandIndex.objects.filter(scan=scan).order_by('rank')
        )

        if len(all_indices) < 2:
            logger.warning(
                "Scan %s has fewer than 2 brands indexed — limited gap analysis",
                scan.id,
            )

        # Computational gap analysis
        gaps = self._analyze_brand_gaps(brand_index, all_indices, scan)

        # Build LLM prompt
        category_name = scan.category.name
        prompt = self._build_recommendation_prompt(
            brand_name=brand_index.brand_name,
            brand_index=brand_index,
            gaps=gaps,
            category_name=category_name,
        )

        system_prompt = (
            "You are a brand strategy advisor specializing in AI visibility and "
            "share of voice optimization. You analyze brand positioning data from "
            "AI model outputs and generate specific, actionable recommendations.\n\n"
            "IMPORTANT: Respond ONLY with a valid JSON array of recommendation objects. "
            "No markdown, no code fences, no explanatory text."
        )

        # Call LLM
        raw_response = self._call_llm(prompt, system_prompt)
        if not raw_response:
            return []

        # Parse and validate
        recommendations = self._parse_recommendations(raw_response)

        # Sort by priority (high > medium > low)
        recommendations.sort(key=lambda r: PRIORITY_ORDER.get(r.get('priority', 'low'), 2))

        return recommendations[:top_n]

    # ==================================================================
    # 2. _analyze_brand_gaps
    # ==================================================================

    def _analyze_brand_gaps(
        self,
        brand_index: CategoryBrandIndex,
        all_indices: List[CategoryBrandIndex],
        scan: CategoryScan,
    ) -> dict:
        """
        Compare a brand against category leaders in each stage and identify
        specific, actionable gaps.

        Returns:
            {
                'overall': {
                    'rank': int,
                    'total_brands': int,
                    'mention_rate_gap': Decimal,   # gap to #1
                    'fms_gap': Decimal,
                    'sov_gap': Decimal,
                    'sentiment_gap': Decimal,
                },
                'stage_gaps': {
                    'awareness': {
                        'brand_mention_rate': Decimal,
                        'leader_mention_rate': Decimal,
                        'leader_name': str,
                        'gap': Decimal,
                    },
                    ...
                },
                'missing_attributes': {
                    'adjectives': [...],
                    'features': [...],
                    'trust_signals': [...],
                },
                'weak_stages': [str, ...],      # stages where brand is absent or bottom quartile
                'competitor_strengths': [...],   # top competitors and their advantages
                'narrative_gaps': [...],         # territories the brand is absent from
            }
        """
        total_brands = len(all_indices)
        leader = all_indices[0] if all_indices else None

        # -- Overall gaps vs. #1 --
        overall = {
            'rank': brand_index.rank,
            'total_brands': total_brands,
            'mention_rate_gap': Decimal('0'),
            'fms_gap': Decimal('0'),
            'sov_gap': Decimal('0'),
            'sentiment_gap': Decimal('0'),
        }
        if leader and leader.brand_name.lower() != brand_index.brand_name.lower():
            overall['mention_rate_gap'] = leader.mention_rate - brand_index.mention_rate
            overall['fms_gap'] = leader.first_mention_share - brand_index.first_mention_share
            overall['sov_gap'] = leader.share_of_voice - brand_index.share_of_voice
            overall['sentiment_gap'] = leader.avg_sentiment_score - brand_index.avg_sentiment_score

        # -- Stage-level gaps --
        brand_stage_metrics = brand_index.stage_metrics or {}
        stage_gaps = {}
        weak_stages = []

        for stage in STAGES:
            brand_stage = brand_stage_metrics.get(stage, {})
            brand_mr = Decimal(str(brand_stage.get('mention_rate', 0)))

            # Find stage leader across all brands
            stage_leader_name = ''
            stage_leader_mr = Decimal('0')
            for idx in all_indices:
                idx_stage = (idx.stage_metrics or {}).get(stage, {})
                idx_mr = Decimal(str(idx_stage.get('mention_rate', 0)))
                if idx_mr > stage_leader_mr:
                    stage_leader_mr = idx_mr
                    stage_leader_name = idx.brand_name

            gap = stage_leader_mr - brand_mr
            stage_gaps[stage] = {
                'brand_mention_rate': brand_mr,
                'leader_mention_rate': stage_leader_mr,
                'leader_name': stage_leader_name,
                'gap': gap,
            }

            # Weak stage: brand is absent (MR == 0) or gap > 20pp
            if brand_mr == 0 or gap > Decimal('20'):
                weak_stages.append(stage)

        # -- Missing attributes --
        # Collect top attributes from the top 3 brands (excluding self)
        leader_adjectives = set()
        leader_features = set()
        leader_trust_signals = set()

        top_competitors = [
            idx for idx in all_indices
            if idx.brand_name.lower() != brand_index.brand_name.lower()
        ][:3]

        for comp in top_competitors:
            for adj in (comp.top_adjectives or []):
                name = adj.get('adjective', adj.get('name', ''))
                if name:
                    leader_adjectives.add(name.lower())
            for feat in (comp.top_features or []):
                name = feat.get('feature', feat.get('name', ''))
                if name:
                    leader_features.add(name.lower())
            for ts in (comp.top_trust_signals or []):
                name = ts.get('signal', ts.get('name', ''))
                if name:
                    leader_trust_signals.add(name.lower())

        # Brand's own attributes
        brand_adjectives = {
            (a.get('adjective', a.get('name', ''))).lower()
            for a in (brand_index.top_adjectives or [])
            if a.get('adjective') or a.get('name')
        }
        brand_features = {
            (f.get('feature', f.get('name', ''))).lower()
            for f in (brand_index.top_features or [])
            if f.get('feature') or f.get('name')
        }
        brand_trust_signals = {
            (t.get('signal', t.get('name', ''))).lower()
            for t in (brand_index.top_trust_signals or [])
            if t.get('signal') or t.get('name')
        }

        missing_attributes = {
            'adjectives': sorted(leader_adjectives - brand_adjectives),
            'features': sorted(leader_features - brand_features),
            'trust_signals': sorted(leader_trust_signals - brand_trust_signals),
        }

        # -- Competitor strengths --
        competitor_strengths = []
        for comp in top_competitors:
            strengths = []
            if comp.mention_rate > brand_index.mention_rate:
                strengths.append(
                    f"higher mention rate ({comp.mention_rate}% vs {brand_index.mention_rate}%)"
                )
            if comp.first_mention_share > brand_index.first_mention_share:
                strengths.append(
                    f"stronger first-mention share ({comp.first_mention_share}% vs {brand_index.first_mention_share}%)"
                )
            if comp.avg_sentiment_score > brand_index.avg_sentiment_score:
                strengths.append(
                    f"better sentiment ({comp.avg_sentiment_score} vs {brand_index.avg_sentiment_score})"
                )
            if strengths:
                competitor_strengths.append({
                    'brand': comp.brand_name,
                    'rank': comp.rank,
                    'strengths': strengths,
                })

        # -- Narrative gaps --
        # Stages where competitors are recommended but this brand is not
        narrative_gaps = []
        for stage in STAGES:
            brand_stage = brand_stage_metrics.get(stage, {})
            brand_recommended = brand_stage.get('recommended_count', 0)
            if brand_recommended == 0:
                # Check if any competitor is recommended in this stage
                for comp in top_competitors:
                    comp_stage = (comp.stage_metrics or {}).get(stage, {})
                    if comp_stage.get('recommended_count', 0) > 0:
                        narrative_gaps.append(
                            f"{stage}: {comp.brand_name} is recommended but {brand_index.brand_name} is absent"
                        )
                        break

        return {
            'overall': overall,
            'stage_gaps': stage_gaps,
            'missing_attributes': missing_attributes,
            'weak_stages': weak_stages,
            'competitor_strengths': competitor_strengths,
            'narrative_gaps': narrative_gaps,
        }

    # ==================================================================
    # 3. _build_recommendation_prompt
    # ==================================================================

    def _build_recommendation_prompt(
        self,
        brand_name: str,
        brand_index: CategoryBrandIndex,
        gaps: dict,
        category_name: str,
    ) -> str:
        """
        Build the LLM prompt with all gap analysis context.

        Instructs the LLM to output a JSON array of recommendation objects
        with the exact schema required.
        """
        overall = gaps['overall']
        stage_gaps = gaps['stage_gaps']
        missing = gaps['missing_attributes']
        weak_stages = gaps['weak_stages']
        comp_strengths = gaps['competitor_strengths']
        narrative_gaps = gaps['narrative_gaps']

        # Format stage gap summary
        stage_lines = []
        for stage, data in stage_gaps.items():
            marker = ' [WEAK]' if stage in weak_stages else ''
            stage_lines.append(
                f"  - {stage}{marker}: brand MR={data['brand_mention_rate']}%, "
                f"leader={data['leader_name']} at {data['leader_mention_rate']}%, "
                f"gap={data['gap']}pp"
            )
        stage_summary = '\n'.join(stage_lines)

        # Format competitor strengths
        comp_lines = []
        for cs in comp_strengths:
            strengths_str = '; '.join(cs['strengths'])
            comp_lines.append(f"  - {cs['brand']} (#{cs['rank']}): {strengths_str}")
        comp_summary = '\n'.join(comp_lines) if comp_lines else '  (none identified)'

        # Format missing attributes
        missing_lines = []
        if missing['adjectives']:
            missing_lines.append(f"  - Adjectives leaders have: {', '.join(missing['adjectives'][:10])}")
        if missing['features']:
            missing_lines.append(f"  - Features leaders have: {', '.join(missing['features'][:10])}")
        if missing['trust_signals']:
            missing_lines.append(f"  - Trust signals leaders have: {', '.join(missing['trust_signals'][:10])}")
        missing_summary = '\n'.join(missing_lines) if missing_lines else '  (none identified)'

        # Format narrative gaps
        narrative_summary = '\n'.join(f"  - {g}" for g in narrative_gaps) if narrative_gaps else '  (none identified)'

        # Current brand metrics
        brand_metrics = (
            f"  Mention Rate: {brand_index.mention_rate}%\n"
            f"  First Mention Share: {brand_index.first_mention_share}%\n"
            f"  Share of Voice: {brand_index.share_of_voice}%\n"
            f"  Avg Sentiment: {brand_index.avg_sentiment_score}\n"
            f"  Rank: #{brand_index.rank} of {overall['total_brands']}\n"
            f"  Dominant Role: {brand_index.dominant_role}"
        )

        prompt = f"""Analyze the following brand positioning data for "{brand_name}" in the "{category_name}" category and generate specific, actionable recommendations.

## Current Brand Metrics
{brand_metrics}

## Gaps vs. Category Leader
  Mention Rate gap: {overall['mention_rate_gap']}pp
  First Mention Share gap: {overall['fms_gap']}pp
  Share of Voice gap: {overall['sov_gap']}pp
  Sentiment gap: {overall['sentiment_gap']}

## Stage-by-Stage Analysis
{stage_summary}

## Competitor Advantages
{comp_summary}

## Missing Attributes (leaders have, brand doesn't)
{missing_summary}

## Narrative Gaps
{narrative_summary}

## Instructions
Generate a JSON array of 5-7 specific, actionable recommendations. Each recommendation must be a JSON object with exactly these fields:
- "action" (string): A specific, concrete action statement (e.g., "Publish clinical study content on ceramide benefits")
- "category" (string): One of: "content", "seo", "pr", "product", "partnership"
- "priority" (string): One of: "high", "medium", "low"
- "target_stage" (string): The buyer journey stage this addresses. One of: "awareness", "consideration", "comparison", "trust_risk", "conversion"
- "expected_impact" (string): Quantified expected impact (e.g., "Could increase trust_risk mention rate by 5-10%")
- "reasoning" (string): Why this action matters given the data above
- "competitor_reference" (string): Which competitor this helps counter and why
- "effort" (string): One of: "low", "medium", "high"

Focus on:
1. Closing the biggest stage-level gaps first
2. Acquiring missing attributes that leaders have
3. Countering specific competitor advantages
4. Filling narrative territories where the brand is absent

Respond with ONLY the JSON array. No other text."""

        return prompt

    # ==================================================================
    # 4. track_outcome
    # ==================================================================

    def track_outcome(
        self,
        scan_current: CategoryScan,
        scan_baseline: CategoryScan,
        brand_name: str,
    ) -> dict:
        """
        Compare a brand's metrics between a baseline scan and a current scan.
        Computes actual impact: delta in mention_rate, FMS, SOV, sentiment, rank.

        This method is purely computational and does not depend on whether the
        brand actually followed any recommendations. It simply measures what
        changed.

        Args:
            scan_current: The more recent CategoryScan.
            scan_baseline: The earlier CategoryScan to compare against.
            brand_name: The brand to track (case-insensitive).

        Returns:
            Outcome dict with before/after metrics, deltas, and improvement score.
            Empty dict if brand is not found in either scan.
        """
        idx_before = self._get_brand_index(scan_baseline, brand_name)
        idx_after = self._get_brand_index(scan_current, brand_name)

        if idx_before is None or idx_after is None:
            missing_in = []
            if idx_before is None:
                missing_in.append(f"baseline scan {scan_baseline.id}")
            if idx_after is None:
                missing_in.append(f"current scan {scan_current.id}")
            logger.warning(
                "Brand '%s' not found in %s — cannot track outcome",
                brand_name, ' and '.join(missing_in),
            )
            return {}

        # Compute elapsed time
        baseline_date = scan_baseline.completed_at or scan_baseline.created_at
        current_date = scan_current.completed_at or scan_current.created_at
        days_elapsed = (current_date - baseline_date).total_seconds() / 86400.0

        # Metrics before and after
        metrics_before = {
            'mention_rate': idx_before.mention_rate,
            'first_mention_share': idx_before.first_mention_share,
            'share_of_voice': idx_before.share_of_voice,
            'sentiment': idx_before.avg_sentiment_score,
            'rank': idx_before.rank,
        }
        metrics_after = {
            'mention_rate': idx_after.mention_rate,
            'first_mention_share': idx_after.first_mention_share,
            'share_of_voice': idx_after.share_of_voice,
            'sentiment': idx_after.avg_sentiment_score,
            'rank': idx_after.rank,
        }

        # Deltas
        deltas = {
            'mention_rate': idx_after.mention_rate - idx_before.mention_rate,
            'first_mention_share': idx_after.first_mention_share - idx_before.first_mention_share,
            'share_of_voice': idx_after.share_of_voice - idx_before.share_of_voice,
            'sentiment': idx_after.avg_sentiment_score - idx_before.avg_sentiment_score,
            'rank_change': idx_before.rank - idx_after.rank,  # positive = improved
        }

        # Weighted improvement score
        # Normalize each delta to a 0-1 scale (capped), then weight.
        # A +10pp in mention_rate is considered a 1.0 improvement on that axis.
        raw_scores = {
            'mention_rate': min(max(float(deltas['mention_rate']) / 10.0, -1.0), 1.0),
            'first_mention_share': min(max(float(deltas['first_mention_share']) / 10.0, -1.0), 1.0),
            'share_of_voice': min(max(float(deltas['share_of_voice']) / 10.0, -1.0), 1.0),
            'sentiment': min(max(float(deltas['sentiment']) / 0.5, -1.0), 1.0),
        }
        improvement_score = sum(
            raw_scores[k] * float(IMPROVEMENT_WEIGHTS[k])
            for k in IMPROVEMENT_WEIGHTS
        )
        # Round to 3 decimal places
        improvement_score = round(improvement_score, 3)

        # Overall improved: positive improvement_score
        improved = improvement_score > 0

        return {
            'brand_name': idx_after.brand_name,
            'baseline_scan_id': str(scan_baseline.id),
            'current_scan_id': str(scan_current.id),
            'days_elapsed': round(days_elapsed, 1),
            'metrics_before': metrics_before,
            'metrics_after': metrics_after,
            'deltas': deltas,
            'improved': improved,
            'improvement_score': improvement_score,
        }

    # ==================================================================
    # 5. get_brand_trajectory
    # ==================================================================

    def get_brand_trajectory(
        self,
        category: CategoryProfile,
        brand_name: str,
        limit: int = 10,
    ) -> List[dict]:
        """
        Load all completed scans for a category and return a time-series
        of the brand's metrics across those scans.

        Args:
            category: The CategoryProfile to query.
            brand_name: The brand to track (case-insensitive).
            limit: Maximum number of data points to return.

        Returns:
            List of metric snapshots ordered by scan date (oldest first).
            Each entry contains scan_id, date, mention_rate, fms, sov, rank,
            and sentiment.
        """
        # Load completed scans, oldest first
        scans = list(
            CategoryScan.objects.filter(
                category=category,
                status='completed',
            ).order_by('created_at')[:limit]
        )

        if not scans:
            return []

        # Collect scan IDs and prefetch brand indices
        scan_ids = [s.id for s in scans]
        brand_key = brand_name.strip().lower()

        # Fetch all brand indices for this brand across these scans in one query
        indices = CategoryBrandIndex.objects.filter(
            scan_id__in=scan_ids,
        )
        # Build a lookup: scan_id -> brand_index (case-insensitive match)
        index_by_scan: Dict[str, CategoryBrandIndex] = {}
        for idx in indices:
            if idx.brand_name.strip().lower() == brand_key:
                index_by_scan[str(idx.scan_id)] = idx

        trajectory = []
        for scan in scans:
            idx = index_by_scan.get(str(scan.id))
            if idx is None:
                # Brand not found in this scan — skip
                continue

            scan_date = scan.completed_at or scan.created_at
            trajectory.append({
                'scan_id': str(scan.id),
                'date': scan_date.isoformat(),
                'mention_rate': idx.mention_rate,
                'fms': idx.first_mention_share,
                'sov': idx.share_of_voice,
                'rank': idx.rank,
                'sentiment': idx.avg_sentiment_score,
            })

        return trajectory

    # ==================================================================
    # 6. _call_llm
    # ==================================================================

    def _call_llm(self, prompt: str, system_prompt: str) -> str:
        """
        Call OpenAI gpt-4o-mini with structured JSON output.

        Uses lazy client initialization. Returns empty string on failure.

        Args:
            prompt: The user prompt.
            system_prompt: The system prompt.

        Returns:
            Raw response content string, or empty string on error.
        """
        model = 'gpt-4o-mini'
        try:
            response = self.client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ],
                max_tokens=4000,
                temperature=0.4,
                response_format={"type": "json_object"},
            )
            content = response.choices[0].message.content or ''
            return content.strip()
        except Exception as e:
            logger.error(
                "LLM call failed (model=%s): %s", model, e, exc_info=True,
            )
            return ''

    # ==================================================================
    # Private helpers
    # ==================================================================

    def _get_brand_index(
        self,
        scan: CategoryScan,
        brand_name: str,
    ) -> Optional[CategoryBrandIndex]:
        """
        Look up a brand's CategoryBrandIndex in a scan (case-insensitive).

        Returns None if the brand is not found.
        """
        brand_key = brand_name.strip().lower()
        indices = CategoryBrandIndex.objects.filter(scan=scan)
        for idx in indices:
            if idx.brand_name.strip().lower() == brand_key:
                return idx
        return None

    def _parse_recommendations(self, raw_response: str) -> List[dict]:
        """
        Parse LLM JSON response into a list of validated recommendation dicts.

        Handles:
          - Direct JSON array
          - JSON object with a 'recommendations' key containing an array
          - Markdown code fences around JSON
          - Trailing commas and other minor JSON quirks
        """
        cleaned = raw_response.strip()

        # Strip markdown code fences
        if cleaned.startswith('```'):
            cleaned = re.sub(r'^```\w*\s*', '', cleaned)
            cleaned = re.sub(r'\s*```$', '', cleaned)
            cleaned = cleaned.strip()

        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError:
            # Try to extract JSON array from the response
            bracket_start = cleaned.find('[')
            bracket_end = cleaned.rfind(']')
            if bracket_start != -1 and bracket_end != -1:
                try:
                    parsed = json.loads(cleaned[bracket_start:bracket_end + 1])
                except json.JSONDecodeError:
                    logger.warning(
                        "Failed to parse LLM recommendations response as JSON"
                    )
                    return []
            else:
                logger.warning(
                    "No JSON array found in LLM recommendations response"
                )
                return []

        # Handle JSON object with 'recommendations' key
        if isinstance(parsed, dict):
            # Look for a key that contains the array
            for key in ('recommendations', 'actions', 'results', 'data'):
                if key in parsed and isinstance(parsed[key], list):
                    parsed = parsed[key]
                    break
            else:
                # If it's a single recommendation object, wrap it
                if 'action' in parsed:
                    parsed = [parsed]
                else:
                    logger.warning(
                        "LLM returned a JSON object without a recognizable array key"
                    )
                    return []

        if not isinstance(parsed, list):
            logger.warning("LLM response is not a JSON array: %s", type(parsed))
            return []

        # Validate and normalize each recommendation
        valid_categories = {'content', 'seo', 'pr', 'product', 'partnership'}
        valid_priorities = {'high', 'medium', 'low'}
        valid_efforts = {'low', 'medium', 'high'}
        valid_stages = set(STAGES)

        validated = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            if not item.get('action'):
                continue

            rec = {
                'action': str(item.get('action', '')),
                'category': str(item.get('category', 'content')).lower(),
                'priority': str(item.get('priority', 'medium')).lower(),
                'target_stage': str(item.get('target_stage', 'awareness')).lower(),
                'expected_impact': str(item.get('expected_impact', '')),
                'reasoning': str(item.get('reasoning', '')),
                'competitor_reference': str(item.get('competitor_reference', '')),
                'effort': str(item.get('effort', 'medium')).lower(),
            }

            # Clamp to valid values
            if rec['category'] not in valid_categories:
                rec['category'] = 'content'
            if rec['priority'] not in valid_priorities:
                rec['priority'] = 'medium'
            if rec['effort'] not in valid_efforts:
                rec['effort'] = 'medium'
            if rec['target_stage'] not in valid_stages:
                rec['target_stage'] = 'awareness'

            validated.append(rec)

        return validated
