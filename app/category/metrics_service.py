"""
Category Metrics Service.

Computes aggregated brand metrics from extracted mentions and produces
CategoryBrandIndex records — the primary output of a category scan.

Given a completed CategoryScan with CategoryBrandMention records already
created (by the extraction service), this service computes:

  - Mention Rate, First Mention Share, Share of Voice
  - Average Sentiment Score, Average Position
  - Role breakdowns (recommended / compared / warned / listed)
  - Per-stage metrics (awareness, consideration, comparison, trust_risk, conversion)
  - Top attributes (adjectives, features, problems, trust signals)
  - Co-occurrence rates between brands
  - Week-over-week deltas from previous scan
  - Ranking by mention_rate

No LLM calls — pure aggregation and math.
"""

import logging
from collections import defaultdict, Counter
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Set

from django.db import transaction

from app.category.models import (
    CategoryScan,
    CategoryScanExecution,
    CategoryBrandMention,
    CategoryBrandIndex,
    CategoryProfile,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

SENTIMENT_SCORES: Dict[str, float] = {
    'positive': 1.0,
    'negative': -1.0,
    'neutral': 0.0,
    'mixed': 0.0,
}

STAGES = ['awareness', 'consideration', 'comparison', 'trust_risk', 'conversion']

ROLE_FIELDS = {
    'recommended': 'recommended_count',
    'compared': 'compared_count',
    'warned_against': 'warned_count',
    'listed': 'listed_count',
}


class CategoryMetricsService:
    """
    Computes aggregated brand metrics from extracted mentions.
    Produces CategoryBrandIndex records — the primary output of a category scan.
    """

    SENTIMENT_SCORES = SENTIMENT_SCORES

    # ------------------------------------------------------------------
    # Main entry point
    # ------------------------------------------------------------------

    def compute_metrics(self, scan: CategoryScan) -> Dict[str, Any]:
        """
        Main entry point.  Compute all metrics for a completed scan.

        Steps:
            1. Load all CategoryBrandMention records for this scan
            2. Group by brand_name
            3. Compute per-brand metrics
            4. Compute co-occurrence
            5. Compute deltas from previous scan
            6. Assign ranks
            7. Bulk-create CategoryBrandIndex records
            8. Update scan summary fields (brands_discovered, total_mentions)

        Returns:
            Summary dict with leaderboard and key stats.
        """
        logger.info(
            "Computing metrics for scan %s (category=%s)",
            scan.id, scan.category.name,
        )

        # 1. Load all mentions with related execution + prompt (avoid N+1)
        mentions = list(
            CategoryBrandMention.objects
            .filter(scan=scan)
            .select_related('execution', 'execution__prompt')
        )

        if not mentions:
            logger.warning(
                "No brand mentions found for scan %s — returning empty results",
                scan.id,
            )
            self._update_scan_summary(scan, brands_discovered=0, total_mentions=0)
            return self._empty_summary(scan)

        # Total completed executions for the scan
        total_executions = CategoryScanExecution.objects.filter(
            scan=scan, status='completed',
        ).count()

        if total_executions == 0:
            logger.warning(
                "No completed executions for scan %s — returning empty results",
                scan.id,
            )
            self._update_scan_summary(scan, brands_discovered=0, total_mentions=0)
            return self._empty_summary(scan)

        logger.info(
            "Loaded %d mentions across %d completed executions",
            len(mentions), total_executions,
        )

        # 2. Group by brand_name (case-insensitive normalization)
        brand_mentions: Dict[str, List[CategoryBrandMention]] = defaultdict(list)
        for m in mentions:
            key = m.brand_name.strip().lower()
            brand_mentions[key].append(m)

        # Use the first occurrence's casing as the canonical name
        canonical_names: Dict[str, str] = {}
        for m in mentions:
            key = m.brand_name.strip().lower()
            if key not in canonical_names:
                canonical_names[key] = m.brand_name.strip()

        total_mentions_all = len(mentions)

        logger.info(
            "Found %d unique brands with %d total mentions",
            len(brand_mentions), total_mentions_all,
        )

        # 3. Compute per-brand metrics
        brand_metrics: Dict[str, Dict[str, Any]] = {}
        all_brand_executions: Dict[str, Set] = {}

        for brand_key, brand_mention_list in brand_mentions.items():
            metrics = self._compute_brand_metrics(
                brand_name=canonical_names[brand_key],
                mentions=brand_mention_list,
                total_executions=total_executions,
                total_mentions_all=total_mentions_all,
            )

            # Stage metrics
            metrics['stage_metrics'] = self._compute_stage_metrics(
                brand_mention_list, scan,
            )

            # Top attributes
            metrics['top_adjectives'] = self._compute_top_attributes(
                brand_mention_list, 'adjectives',
            )
            metrics['top_features'] = self._compute_top_attributes(
                brand_mention_list, 'features',
            )
            metrics['top_problems'] = self._compute_top_attributes(
                brand_mention_list, 'problems_addressed',
            )
            metrics['top_trust_signals'] = self._compute_top_attributes(
                brand_mention_list, 'trust_signals',
            )

            brand_metrics[brand_key] = metrics

            # Collect execution IDs for co-occurrence
            exec_ids = {m.execution_id for m in brand_mention_list}
            all_brand_executions[brand_key] = exec_ids

        # 4. Compute co-occurrence for each brand
        for brand_key in brand_metrics:
            brand_metrics[brand_key]['co_occurring_brands'] = self._compute_co_occurrence(
                brand_executions=all_brand_executions[brand_key],
                all_brand_executions=all_brand_executions,
                current_brand=brand_key,
                canonical_names=canonical_names,
            )

        # 5. Compute deltas from previous scan
        deltas = self._compute_deltas(scan, brand_metrics, canonical_names)
        for brand_key, delta_dict in deltas.items():
            brand_metrics[brand_key]['mention_rate_delta'] = delta_dict.get('mention_rate_delta')
            brand_metrics[brand_key]['first_mention_share_delta'] = delta_dict.get('fms_delta')
            brand_metrics[brand_key]['sov_delta'] = delta_dict.get('sov_delta')

        # Ensure brands without deltas have None values
        for brand_key in brand_metrics:
            brand_metrics[brand_key].setdefault('mention_rate_delta', None)
            brand_metrics[brand_key].setdefault('first_mention_share_delta', None)
            brand_metrics[brand_key].setdefault('sov_delta', None)

        # 6. Assign ranks (by mention_rate desc, ties broken by FMS then SOV)
        ranked_brands = sorted(
            brand_metrics.keys(),
            key=lambda k: (
                brand_metrics[k]['mention_rate'],
                brand_metrics[k]['first_mention_share'],
                brand_metrics[k]['share_of_voice'],
            ),
            reverse=True,
        )
        for rank, brand_key in enumerate(ranked_brands, start=1):
            brand_metrics[brand_key]['rank'] = rank

        # 7. Bulk-create CategoryBrandIndex records (idempotent)
        self._persist_brand_indices(scan, brand_metrics, canonical_names)

        # 8. Update scan summary
        self._update_scan_summary(
            scan,
            brands_discovered=len(brand_metrics),
            total_mentions=total_mentions_all,
        )

        logger.info(
            "Metrics computation complete for scan %s: %d brands indexed",
            scan.id, len(brand_metrics),
        )

        return self._build_summary(scan, brand_metrics, canonical_names, ranked_brands)

    # ------------------------------------------------------------------
    # Per-brand metric computation
    # ------------------------------------------------------------------

    def _compute_brand_metrics(
        self,
        brand_name: str,
        mentions: List[CategoryBrandMention],
        total_executions: int,
        total_mentions_all: int,
    ) -> Dict[str, Any]:
        """
        Compute all core metrics for a single brand.

        Args:
            brand_name: The canonical brand name.
            mentions: List of CategoryBrandMention for this brand.
            total_executions: Total completed executions in the scan.
            total_mentions_all: Total mentions across ALL brands.

        Returns:
            Dict with all metric values.
        """
        total_mentions = len(mentions)

        # Unique executions where this brand appears
        execution_ids = {m.execution_id for m in mentions}
        total_prompts_appeared = len(execution_ids)

        # Mention Rate: % of executions where brand appears
        mention_rate = Decimal(
            str((total_prompts_appeared / max(total_executions, 1)) * 100)
        ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

        # First Mention Share: % of executions where brand has position 1
        first_mentions = set()
        for m in mentions:
            if m.mention_position == 1:
                first_mentions.add(m.execution_id)
        first_mention_share = Decimal(
            str((len(first_mentions) / max(total_executions, 1)) * 100)
        ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

        # Share of Voice: brand mentions / total mentions across all brands
        share_of_voice = Decimal(
            str((total_mentions / max(total_mentions_all, 1)) * 100)
        ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

        # Average Sentiment Score
        sentiment_values = [
            self.SENTIMENT_SCORES.get(m.sentiment, 0.0) for m in mentions
        ]
        avg_sentiment = Decimal(
            str(sum(sentiment_values) / max(len(sentiment_values), 1))
        ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

        # Average Position (lower = better)
        positions = [m.mention_position for m in mentions if m.mention_position > 0]
        avg_position = Decimal(
            str(sum(positions) / max(len(positions), 1))
        ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) if positions else Decimal('0.00')

        # Role breakdown
        role_counts = Counter(m.role for m in mentions)

        return {
            'brand_name': brand_name,
            'mention_rate': mention_rate,
            'first_mention_share': first_mention_share,
            'share_of_voice': share_of_voice,
            'avg_sentiment_score': avg_sentiment,
            'avg_position': avg_position,
            'total_mentions': total_mentions,
            'total_prompts_appeared': total_prompts_appeared,
            'recommended_count': role_counts.get('recommended', 0),
            'compared_count': role_counts.get('compared', 0),
            'warned_count': role_counts.get('warned_against', 0),
            'listed_count': role_counts.get('listed', 0),
        }

    # ------------------------------------------------------------------
    # Stage metrics
    # ------------------------------------------------------------------

    def _compute_stage_metrics(
        self,
        brand_mentions: List[CategoryBrandMention],
        scan: CategoryScan,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Compute per-stage breakdown of metrics.

        Groups mentions by their execution's prompt's stage.
        For each stage, computes mention_rate, first_mention_share,
        share_of_voice, and avg_sentiment.

        Returns:
            Dict mapping stage name to metric dict.
        """
        # Group mentions by stage
        mentions_by_stage: Dict[str, List[CategoryBrandMention]] = defaultdict(list)
        for m in brand_mentions:
            stage = self._get_mention_stage(m)
            if stage:
                mentions_by_stage[stage].append(m)

        # Get all mentions in each stage (for SOV denominator)
        all_mentions_by_stage: Dict[str, int] = defaultdict(int)
        all_mentions = CategoryBrandMention.objects.filter(scan=scan).select_related(
            'execution__prompt'
        )
        for m in all_mentions:
            stage = self._get_mention_stage(m)
            if stage:
                all_mentions_by_stage[stage] += 1

        # Get total executions per stage
        executions_by_stage: Dict[str, int] = defaultdict(int)
        completed_executions = CategoryScanExecution.objects.filter(
            scan=scan, status='completed',
        ).select_related('prompt')
        for ex in completed_executions:
            stage = ex.prompt.stage if ex.prompt else None
            if stage:
                executions_by_stage[stage] += 1

        stage_metrics: Dict[str, Dict[str, Any]] = {}
        for stage in STAGES:
            stage_mentions = mentions_by_stage.get(stage, [])
            if not stage_mentions:
                continue

            stage_total_executions = executions_by_stage.get(stage, 0)
            stage_total_mentions = all_mentions_by_stage.get(stage, 0)

            # Unique executions where this brand appears in this stage
            stage_exec_ids = {m.execution_id for m in stage_mentions}
            stage_prompts_appeared = len(stage_exec_ids)

            # Stage mention rate
            stage_mention_rate = Decimal(
                str((stage_prompts_appeared / max(stage_total_executions, 1)) * 100)
            ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

            # Stage FMS
            stage_first = sum(
                1 for m in stage_mentions if m.mention_position == 1
            )
            # Deduplicate: count unique executions where brand is first
            first_exec_ids = {
                m.execution_id for m in stage_mentions if m.mention_position == 1
            }
            stage_fms = Decimal(
                str((len(first_exec_ids) / max(stage_total_executions, 1)) * 100)
            ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

            # Stage SOV
            stage_sov = Decimal(
                str((len(stage_mentions) / max(stage_total_mentions, 1)) * 100)
            ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

            # Stage sentiment
            stage_sentiments = [
                self.SENTIMENT_SCORES.get(m.sentiment, 0.0) for m in stage_mentions
            ]
            stage_avg_sentiment = Decimal(
                str(sum(stage_sentiments) / max(len(stage_sentiments), 1))
            ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

            stage_metrics[stage] = {
                'mention_rate': str(stage_mention_rate),
                'first_mention_share': str(stage_fms),
                'share_of_voice': str(stage_sov),
                'avg_sentiment': str(stage_avg_sentiment),
                'total_mentions': len(stage_mentions),
                'total_prompts_appeared': stage_prompts_appeared,
            }

        return stage_metrics

    @staticmethod
    def _get_mention_stage(mention: CategoryBrandMention) -> Optional[str]:
        """
        Get the stage for a mention by traversing execution -> prompt -> stage.

        Returns None if the relationship chain is broken.
        """
        try:
            execution = mention.execution
            if execution and execution.prompt:
                return execution.prompt.stage
        except Exception:
            pass
        return None

    # ------------------------------------------------------------------
    # Top attributes
    # ------------------------------------------------------------------

    def _compute_top_attributes(
        self,
        mentions: List[CategoryBrandMention],
        field_name: str,
        top_n: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        Aggregate a JSON list field (adjectives, features, etc.) across mentions.

        Args:
            mentions: Brand mentions to aggregate.
            field_name: The model field name (e.g. 'adjectives', 'features').
            top_n: Number of top items to return.

        Returns:
            Top N by frequency as [{'name': x, 'count': n}].
        """
        counter: Counter = Counter()
        for m in mentions:
            values = getattr(m, field_name, None)
            if not values or not isinstance(values, list):
                continue
            for item in values:
                if isinstance(item, str) and item.strip():
                    # Normalize: lowercase, strip whitespace
                    normalized = item.strip().lower()
                    counter[normalized] += 1

        return [
            {'name': name, 'count': count}
            for name, count in counter.most_common(top_n)
        ]

    # ------------------------------------------------------------------
    # Co-occurrence
    # ------------------------------------------------------------------

    def _compute_co_occurrence(
        self,
        brand_executions: Set,
        all_brand_executions: Dict[str, Set],
        current_brand: str,
        canonical_names: Dict[str, str],
        top_n: int = 20,
    ) -> List[Dict[str, Any]]:
        """
        Compute co-occurrence rates between this brand and all other brands.

        Two brands co-occur when they both appear in the same execution.
        co_occurrence_rate = shared_executions / max(brand_executions_count, 1)

        Args:
            brand_executions: Set of execution IDs where this brand appears.
            all_brand_executions: Dict mapping brand_key -> set of execution IDs.
            current_brand: The current brand key (to skip self).
            canonical_names: Mapping of brand_key -> canonical display name.
            top_n: Max number of co-occurring brands to return.

        Returns:
            Sorted list of co-occurrence dicts: [{'brand': X, 'co_occurrence_rate': 0.72}]
        """
        if not brand_executions:
            return []

        co_occurrences: List[Dict[str, Any]] = []
        brand_exec_count = len(brand_executions)

        for other_key, other_executions in all_brand_executions.items():
            if other_key == current_brand:
                continue

            shared = brand_executions & other_executions
            if not shared:
                continue

            rate = round(len(shared) / max(brand_exec_count, 1), 4)
            co_occurrences.append({
                'brand': canonical_names.get(other_key, other_key),
                'co_occurrence_rate': rate,
                'shared_executions': len(shared),
            })

        # Sort by co_occurrence_rate descending
        co_occurrences.sort(key=lambda x: x['co_occurrence_rate'], reverse=True)
        return co_occurrences[:top_n]

    # ------------------------------------------------------------------
    # Deltas from previous scan
    # ------------------------------------------------------------------

    def _compute_deltas(
        self,
        scan: CategoryScan,
        brand_metrics: Dict[str, Dict[str, Any]],
        canonical_names: Dict[str, str],
    ) -> Dict[str, Dict[str, Optional[Decimal]]]:
        """
        Compute week-over-week deltas from the previous completed scan.

        Finds the most recent completed CategoryScan for the same category
        (excluding the current scan), loads its CategoryBrandIndex records,
        and computes deltas for mention_rate, first_mention_share, and
        share_of_voice.

        Args:
            scan: Current CategoryScan.
            brand_metrics: Dict {brand_key: metrics_dict} for current scan.
            canonical_names: Mapping of brand_key -> canonical display name.

        Returns:
            Dict {brand_key: {mention_rate_delta, fms_delta, sov_delta}}
            Missing brands get None deltas.
        """
        # Find previous completed scan for the same category
        previous_scan = (
            CategoryScan.objects
            .filter(
                category=scan.category,
                status='completed',
            )
            .exclude(id=scan.id)
            .order_by('-completed_at', '-created_at')
            .first()
        )

        if not previous_scan:
            logger.info(
                "No previous completed scan found for category '%s' — skipping deltas",
                scan.category.name,
            )
            return {}

        logger.info(
            "Computing deltas against previous scan %s (completed %s)",
            previous_scan.id, previous_scan.completed_at,
        )

        # Load previous brand indices
        previous_indices = CategoryBrandIndex.objects.filter(scan=previous_scan)
        previous_by_name: Dict[str, CategoryBrandIndex] = {}
        for idx in previous_indices:
            key = idx.brand_name.strip().lower()
            previous_by_name[key] = idx

        deltas: Dict[str, Dict[str, Optional[Decimal]]] = {}
        for brand_key, metrics in brand_metrics.items():
            prev = previous_by_name.get(brand_key)
            if prev is None:
                # Brand wasn't in previous scan — delta is None (not 0)
                deltas[brand_key] = {
                    'mention_rate_delta': None,
                    'fms_delta': None,
                    'sov_delta': None,
                }
            else:
                deltas[brand_key] = {
                    'mention_rate_delta': (
                        metrics['mention_rate'] - prev.mention_rate
                    ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP),
                    'fms_delta': (
                        metrics['first_mention_share'] - prev.first_mention_share
                    ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP),
                    'sov_delta': (
                        metrics['share_of_voice'] - prev.share_of_voice
                    ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP),
                }

        # Log delta summary
        brands_with_deltas = sum(
            1 for d in deltas.values()
            if d.get('mention_rate_delta') is not None
        )
        logger.info(
            "Computed deltas for %d brands (%d with previous data, %d new entrants)",
            len(deltas), brands_with_deltas, len(deltas) - brands_with_deltas,
        )

        return deltas

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    @transaction.atomic
    def _persist_brand_indices(
        self,
        scan: CategoryScan,
        brand_metrics: Dict[str, Dict[str, Any]],
        canonical_names: Dict[str, str],
    ) -> None:
        """
        Bulk-create CategoryBrandIndex records for the scan.

        Deletes any existing index records for this scan first (idempotent).
        Wrapped in a transaction for atomicity.
        """
        # Delete existing records for idempotency
        deleted_count, _ = CategoryBrandIndex.objects.filter(scan=scan).delete()
        if deleted_count > 0:
            logger.info(
                "Deleted %d existing CategoryBrandIndex records for scan %s",
                deleted_count, scan.id,
            )

        index_records = []
        for brand_key, metrics in brand_metrics.items():
            record = CategoryBrandIndex(
                scan=scan,
                category=scan.category,
                brand_name=metrics['brand_name'],
                # V1 Core Metrics
                mention_rate=metrics['mention_rate'],
                first_mention_share=metrics['first_mention_share'],
                share_of_voice=metrics['share_of_voice'],
                avg_sentiment_score=metrics['avg_sentiment_score'],
                # Position
                avg_position=metrics['avg_position'],
                total_mentions=metrics['total_mentions'],
                total_prompts_appeared=metrics['total_prompts_appeared'],
                # Roles
                recommended_count=metrics['recommended_count'],
                compared_count=metrics['compared_count'],
                warned_count=metrics['warned_count'],
                listed_count=metrics['listed_count'],
                # Stage breakdown
                stage_metrics=metrics.get('stage_metrics', {}),
                # Attributes
                top_adjectives=metrics.get('top_adjectives', []),
                top_features=metrics.get('top_features', []),
                top_problems=metrics.get('top_problems', []),
                top_trust_signals=metrics.get('top_trust_signals', []),
                # Co-occurrence
                co_occurring_brands=metrics.get('co_occurring_brands', []),
                # Deltas
                mention_rate_delta=metrics.get('mention_rate_delta'),
                first_mention_share_delta=metrics.get('first_mention_share_delta'),
                sov_delta=metrics.get('sov_delta'),
                # Rank
                rank=metrics.get('rank', 0),
            )
            index_records.append(record)

        CategoryBrandIndex.objects.bulk_create(index_records)
        logger.info(
            "Created %d CategoryBrandIndex records for scan %s",
            len(index_records), scan.id,
        )

    @staticmethod
    def _update_scan_summary(
        scan: CategoryScan,
        brands_discovered: int,
        total_mentions: int,
    ) -> None:
        """Update the scan's summary fields after metric computation."""
        scan.brands_discovered = brands_discovered
        scan.total_mentions = total_mentions
        scan.save(update_fields=['brands_discovered', 'total_mentions', 'updated_at'])
        logger.info(
            "Updated scan %s summary: %d brands discovered, %d total mentions",
            scan.id, brands_discovered, total_mentions,
        )

    # ------------------------------------------------------------------
    # Summary and result builders
    # ------------------------------------------------------------------

    def _build_summary(
        self,
        scan: CategoryScan,
        brand_metrics: Dict[str, Dict[str, Any]],
        canonical_names: Dict[str, str],
        ranked_brands: List[str],
    ) -> Dict[str, Any]:
        """
        Build a summary dict from the computed metrics.

        Returns a dict suitable for API response or logging.
        """
        leaderboard = []
        for brand_key in ranked_brands:
            metrics = brand_metrics[brand_key]
            leaderboard.append({
                'rank': metrics['rank'],
                'brand_name': metrics['brand_name'],
                'mention_rate': str(metrics['mention_rate']),
                'first_mention_share': str(metrics['first_mention_share']),
                'share_of_voice': str(metrics['share_of_voice']),
                'avg_sentiment_score': str(metrics['avg_sentiment_score']),
                'avg_position': str(metrics['avg_position']),
                'total_mentions': metrics['total_mentions'],
                'recommended_count': metrics['recommended_count'],
                'mention_rate_delta': (
                    str(metrics['mention_rate_delta'])
                    if metrics.get('mention_rate_delta') is not None else None
                ),
            })

        return {
            'scan_id': str(scan.id),
            'category': scan.category.name,
            'total_brands_discovered': len(brand_metrics),
            'total_mentions': sum(m['total_mentions'] for m in brand_metrics.values()),
            'total_executions': CategoryScanExecution.objects.filter(
                scan=scan, status='completed',
            ).count(),
            'leaderboard': leaderboard,
        }

    @staticmethod
    def _empty_summary(scan: CategoryScan) -> Dict[str, Any]:
        """Return an empty summary for scans with no mentions."""
        return {
            'scan_id': str(scan.id),
            'category': scan.category.name,
            'total_brands_discovered': 0,
            'total_mentions': 0,
            'total_executions': 0,
            'leaderboard': [],
        }

    # ------------------------------------------------------------------
    # Leaderboard
    # ------------------------------------------------------------------

    def get_leaderboard(
        self,
        scan: CategoryScan,
        top_n: int = 20,
    ) -> List[Dict[str, Any]]:
        """
        Get the top N brands for a scan, ordered by mention_rate.

        Returns list of dicts with brand_name and all core metrics.
        """
        indices = (
            CategoryBrandIndex.objects
            .filter(scan=scan)
            .order_by('rank')[:top_n]
        )

        results = []
        for idx in indices:
            results.append({
                'rank': idx.rank,
                'brand_name': idx.brand_name,
                'mention_rate': str(idx.mention_rate),
                'first_mention_share': str(idx.first_mention_share),
                'share_of_voice': str(idx.share_of_voice),
                'avg_sentiment_score': str(idx.avg_sentiment_score),
                'avg_position': str(idx.avg_position),
                'total_mentions': idx.total_mentions,
                'total_prompts_appeared': idx.total_prompts_appeared,
                'recommended_count': idx.recommended_count,
                'compared_count': idx.compared_count,
                'warned_count': idx.warned_count,
                'listed_count': idx.listed_count,
                'mention_rate_delta': (
                    str(idx.mention_rate_delta)
                    if idx.mention_rate_delta is not None else None
                ),
                'first_mention_share_delta': (
                    str(idx.first_mention_share_delta)
                    if idx.first_mention_share_delta is not None else None
                ),
                'sov_delta': (
                    str(idx.sov_delta)
                    if idx.sov_delta is not None else None
                ),
                'dominant_role': idx.dominant_role,
                'is_trending_up': idx.is_trending_up,
                'is_trending_down': idx.is_trending_down,
                'stage_metrics': idx.stage_metrics,
                'top_adjectives': idx.top_adjectives,
                'co_occurring_brands': idx.co_occurring_brands,
            })

        return results

    # ------------------------------------------------------------------
    # Category summary
    # ------------------------------------------------------------------

    def get_category_summary(self, scan: CategoryScan) -> Dict[str, Any]:
        """
        Get a high-level summary of the scan results.

        Returns:
            {
                'total_brands_discovered': int,
                'total_mentions': int,
                'total_executions': int,
                'top_brand': str,
                'most_recommended': str,
                'highest_sentiment': str,
                'biggest_gainer': str (by delta),
                'biggest_loser': str (by delta),
                'stage_leaders': {stage: brand_name},
            }
        """
        indices = list(
            CategoryBrandIndex.objects.filter(scan=scan).order_by('rank')
        )

        if not indices:
            return {
                'total_brands_discovered': 0,
                'total_mentions': 0,
                'total_executions': 0,
                'top_brand': None,
                'most_recommended': None,
                'highest_sentiment': None,
                'biggest_gainer': None,
                'biggest_loser': None,
                'stage_leaders': {},
            }

        total_executions = CategoryScanExecution.objects.filter(
            scan=scan, status='completed',
        ).count()

        # Top brand by rank
        top_brand = indices[0].brand_name if indices else None

        # Most recommended
        most_recommended = max(indices, key=lambda i: i.recommended_count)
        most_recommended_name = (
            most_recommended.brand_name
            if most_recommended.recommended_count > 0 else None
        )

        # Highest sentiment
        highest_sentiment = max(indices, key=lambda i: i.avg_sentiment_score)
        highest_sentiment_name = highest_sentiment.brand_name

        # Biggest gainer / loser (by mention_rate_delta)
        gainers = [
            i for i in indices
            if i.mention_rate_delta is not None and i.mention_rate_delta > 0
        ]
        losers = [
            i for i in indices
            if i.mention_rate_delta is not None and i.mention_rate_delta < 0
        ]

        biggest_gainer = (
            max(gainers, key=lambda i: i.mention_rate_delta).brand_name
            if gainers else None
        )
        biggest_loser = (
            min(losers, key=lambda i: i.mention_rate_delta).brand_name
            if losers else None
        )

        # Stage leaders: for each stage, find the brand with highest mention_rate
        stage_leaders: Dict[str, Optional[str]] = {}
        for stage in STAGES:
            best_brand = None
            best_rate = Decimal('-1')
            for idx in indices:
                stage_data = idx.stage_metrics.get(stage)
                if stage_data:
                    rate = Decimal(str(stage_data.get('mention_rate', '0')))
                    if rate > best_rate:
                        best_rate = rate
                        best_brand = idx.brand_name
            if best_brand:
                stage_leaders[stage] = best_brand

        return {
            'total_brands_discovered': len(indices),
            'total_mentions': sum(i.total_mentions for i in indices),
            'total_executions': total_executions,
            'top_brand': top_brand,
            'most_recommended': most_recommended_name,
            'highest_sentiment': highest_sentiment_name,
            'biggest_gainer': biggest_gainer,
            'biggest_loser': biggest_loser,
            'stage_leaders': stage_leaders,
        }

    # ------------------------------------------------------------------
    # Multi-turn funnel metric merge
    # ------------------------------------------------------------------

    def merge_funnel_metrics(
        self,
        scan: CategoryScan,
        funnel_metrics: Dict[str, Dict[str, Any]],
    ) -> int:
        """
        Merge multi-turn funnel metrics into existing CategoryBrandIndex records.

        Called after ConversationService.compute_scan_funnel_metrics() returns
        per-brand funnel data.  Updates existing index records in-place.

        Args:
            scan:           The CategoryScan instance.
            funnel_metrics: Dict {brand_name_lower: {funnel_survival_rate, ...}}

        Returns:
            Number of index records updated.
        """
        indices = list(CategoryBrandIndex.objects.filter(scan=scan))
        if not indices:
            logger.warning(
                "No CategoryBrandIndex records for scan %s — cannot merge funnel metrics",
                scan.id,
            )
            return 0

        updated = []
        for idx in indices:
            key = idx.brand_name.strip().lower()
            fm = funnel_metrics.get(key)
            if fm is None:
                continue

            idx.funnel_survival_rate = fm.get('funnel_survival_rate')
            idx.funnel_appearance_rate = fm.get('funnel_appearance_rate', {})
            idx.avg_final_position = fm.get('avg_final_position')
            idx.recommendation_hold_rate = fm.get('recommendation_hold_rate')
            idx.elimination_triggers = fm.get('elimination_triggers', [])
            idx.total_conversations = fm.get('total_conversations', 0)
            idx.survived_conversations = fm.get('survived_conversations', 0)
            updated.append(idx)

        if updated:
            CategoryBrandIndex.objects.bulk_update(
                updated,
                fields=[
                    'funnel_survival_rate',
                    'funnel_appearance_rate',
                    'avg_final_position',
                    'recommendation_hold_rate',
                    'elimination_triggers',
                    'total_conversations',
                    'survived_conversations',
                ],
                batch_size=50,
            )

        logger.info(
            "Merged funnel metrics for %d/%d brands in scan %s",
            len(updated), len(indices), scan.id,
        )
        return len(updated)

    # ------------------------------------------------------------------
    # Scan comparison / drift analysis
    # ------------------------------------------------------------------

    def compare_scans(
        self,
        scan_current: CategoryScan,
        scan_previous: CategoryScan,
    ) -> Dict[str, Any]:
        """
        Compare two scans and return drift analysis.

        Returns:
            {
                'new_entrants': [brands in current but not previous],
                'exits': [brands in previous but not current],
                'risers': [brands with positive mention_rate_delta],
                'fallers': [brands with negative mention_rate_delta],
                'stable': [brands with <1% change],
                'rank_changes': [{brand, old_rank, new_rank, change}],
            }
        """
        current_indices = {
            idx.brand_name.strip().lower(): idx
            for idx in CategoryBrandIndex.objects.filter(scan=scan_current)
        }
        previous_indices = {
            idx.brand_name.strip().lower(): idx
            for idx in CategoryBrandIndex.objects.filter(scan=scan_previous)
        }

        current_brands = set(current_indices.keys())
        previous_brands = set(previous_indices.keys())

        # New entrants and exits
        new_entrant_keys = current_brands - previous_brands
        exit_keys = previous_brands - current_brands
        common_keys = current_brands & previous_brands

        # Get canonical names from current indices
        def _get_name(key: str, indices: dict) -> str:
            idx = indices.get(key)
            return idx.brand_name if idx else key

        new_entrants = [
            _get_name(k, current_indices) for k in sorted(new_entrant_keys)
        ]
        exits = [
            _get_name(k, previous_indices) for k in sorted(exit_keys)
        ]

        # Classify common brands
        risers = []
        fallers = []
        stable = []
        rank_changes = []

        stability_threshold = Decimal('1.00')  # less than 1% change = stable

        for key in common_keys:
            curr = current_indices[key]
            prev = previous_indices[key]

            mention_delta = curr.mention_rate - prev.mention_rate
            rank_change = prev.rank - curr.rank  # positive = improvement

            brand_name = curr.brand_name

            if mention_delta > stability_threshold:
                risers.append({
                    'brand': brand_name,
                    'mention_rate_delta': str(mention_delta),
                    'old_mention_rate': str(prev.mention_rate),
                    'new_mention_rate': str(curr.mention_rate),
                })
            elif mention_delta < -stability_threshold:
                fallers.append({
                    'brand': brand_name,
                    'mention_rate_delta': str(mention_delta),
                    'old_mention_rate': str(prev.mention_rate),
                    'new_mention_rate': str(curr.mention_rate),
                })
            else:
                stable.append(brand_name)

            rank_changes.append({
                'brand': brand_name,
                'old_rank': prev.rank,
                'new_rank': curr.rank,
                'change': rank_change,
            })

        # Sort risers by delta descending, fallers by delta ascending
        risers.sort(key=lambda x: Decimal(x['mention_rate_delta']), reverse=True)
        fallers.sort(key=lambda x: Decimal(x['mention_rate_delta']))
        rank_changes.sort(key=lambda x: x['change'], reverse=True)

        return {
            'current_scan_id': str(scan_current.id),
            'previous_scan_id': str(scan_previous.id),
            'new_entrants': new_entrants,
            'exits': exits,
            'risers': risers,
            'fallers': fallers,
            'stable': stable,
            'rank_changes': rank_changes,
            'summary': {
                'total_current': len(current_brands),
                'total_previous': len(previous_brands),
                'new_count': len(new_entrants),
                'exit_count': len(exits),
                'riser_count': len(risers),
                'faller_count': len(fallers),
                'stable_count': len(stable),
            },
        }
