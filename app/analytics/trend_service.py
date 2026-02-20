"""
TrendService — Cross-Run Intelligence & Trend System.

Single entry point: record_trends(sampling_run, brand)
Called after each pipeline run to auto-populate trend data.
"""
import logging
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP

from django.db.models import Q

from app.analytics.models import (
    CompetitorTrend, DimensionTrend, CategoryBenchmark, RunSummary,
    PromptVulnerability,
)
from app.analytics.services import NarrativeTrackingService, AlertService
from app.competitor.models import CompetitorAnalysis
from app.framing.models import DecisionSignal
from app.influence.models import InfluenceScore

logger = logging.getLogger(__name__)

_D = Decimal
_ZERO = _D('0.00')
_HUNDRED = _D('100.00')


def _pct(numerator, denominator):
    """Safe percentage calculation returning Decimal(0-100)."""
    if not denominator:
        return _ZERO
    return (_D(str(numerator)) / _D(str(denominator)) * _HUNDRED).quantize(
        _D('0.01'), rounding=ROUND_HALF_UP
    )


def _percentile(sorted_values, pct):
    """Compute percentile from a sorted list of Decimals."""
    if not sorted_values:
        return _ZERO
    n = len(sorted_values)
    k = (_D(str(pct)) / _HUNDRED) * _D(str(n - 1))
    f = int(k)
    c = f + 1
    if c >= n:
        return sorted_values[-1]
    d = k - _D(str(f))
    return sorted_values[f] + d * (sorted_values[c] - sorted_values[f])


class TrendService:
    """
    Populates trend/summary models after each sampling run.
    Designed to be called once per completed run.
    """

    def record_trends(self, sampling_run, brand):
        """
        Main entry point. Records all trend data for a completed run.
        Returns a summary dict of what was created.
        """
        results = {}

        try:
            results['dimension_trends'] = self._record_dimension_trends(sampling_run, brand)
        except Exception:
            logger.exception("Failed to record dimension trends for run %s", sampling_run.id)
            results['dimension_trends'] = {'error': True}

        try:
            results['competitor_trends'] = self._record_competitor_trends(sampling_run, brand)
        except Exception:
            logger.exception("Failed to record competitor trends for run %s", sampling_run.id)
            results['competitor_trends'] = {'error': True}

        try:
            results['run_summary'] = self._record_run_summary(sampling_run, brand)
        except Exception:
            logger.exception("Failed to record run summary for run %s", sampling_run.id)
            results['run_summary'] = {'error': True}

        try:
            results['category_benchmarks'] = self._update_category_benchmarks(brand)
        except Exception:
            logger.exception("Failed to update category benchmarks for brand %s", brand.id)
            results['category_benchmarks'] = {'error': True}

        try:
            results['narrative'] = self._auto_create_narrative_snapshot(sampling_run, brand)
        except Exception:
            logger.exception("Failed to create narrative snapshot for run %s", sampling_run.id)
            results['narrative'] = {'error': True}

        return results

    # ------------------------------------------------------------------
    # 1. Dimension Trends
    # ------------------------------------------------------------------
    def _record_dimension_trends(self, sampling_run, brand):
        """
        Create DimensionTrend records from InfluenceScore for this run.
        Covers dimension, stage, and overall levels.
        """
        scores = InfluenceScore.objects.filter(
            sampling_run=sampling_run,
            brand=brand,
            level__in=['dimension', 'stage', 'overall'],
        )

        if not scores.exists():
            return {'created': 0}

        # Build lookup of framing distribution per (level, level_ref_id)
        framing_dist = self._compute_framing_distribution(sampling_run, brand)

        trends = []
        for score in scores:
            # Map InfluenceScore level to DimensionTrend fields
            if score.level == 'dimension':
                stage_name = score.metadata.get('stage_name', '') if score.metadata else ''
                dimension_name = score.level_ref_name
            elif score.level == 'stage':
                stage_name = score.level_ref_name
                dimension_name = ''
            else:  # overall
                stage_name = ''
                dimension_name = ''

            # Get framing breakdown for this score's signals
            dist_key = (score.level, score.level_ref_id)
            dist = framing_dist.get(dist_key, {})

            previous_norm = None
            delta_val = None
            if score.previous_score is not None and score.delta is not None:
                # Convert raw previous_score to normalized for display
                prev_raw = float(score.previous_score)
                previous_norm = _D(str(round((prev_raw + 1) * 50, 2)))
                delta_val = score.normalized_score - previous_norm

            trends.append(DimensionTrend(
                brand=brand,
                sampling_run=sampling_run,
                stage_name=stage_name,
                dimension_name=dimension_name,
                level=score.level,
                normalized_score=score.normalized_score,
                previous_score=previous_norm,
                delta=delta_val,
                direction=score.direction,
                signal_count=score.signal_count,
                positive_pct=dist.get('positive', _ZERO),
                negative_pct=dist.get('negative', _ZERO),
                cautious_pct=dist.get('cautious', _ZERO),
                omission_pct=dist.get('omission', _ZERO),
                confidence_low=score.confidence_band_low,
                confidence_high=score.confidence_band_high,
            ))

        # Delete any existing trends for this run+brand to allow re-runs
        DimensionTrend.objects.filter(sampling_run=sampling_run, brand=brand).delete()
        DimensionTrend.objects.bulk_create(trends)
        return {'created': len(trends)}

    def _compute_framing_distribution(self, sampling_run, brand):
        """
        Compute framing percentages grouped by InfluenceScore entity.
        Returns {(level, level_ref_id): {positive: pct, negative: pct, ...}}
        """
        signals = DecisionSignal.objects.filter(
            sampling_run=sampling_run,
            brand=brand,
        ).values_list('framing', 'omission_flag')

        # For overall level: compute across all signals
        overall_counts = defaultdict(int)
        overall_total = 0
        for framing, omission_flag in signals:
            overall_counts[framing] += 1
            if omission_flag:
                overall_counts['omission'] += 1
            overall_total += 1

        # Build overall distribution
        result = {}
        if overall_total:
            result[('overall', 'overall')] = {
                'positive': _pct(overall_counts.get('positive', 0), overall_total),
                'negative': _pct(overall_counts.get('negative', 0), overall_total),
                'cautious': _pct(overall_counts.get('cautious', 0), overall_total),
                'omission': _pct(overall_counts.get('omission', 0), overall_total),
            }

        # For dimension/stage levels, use InfluenceDriver data
        from app.influence.models import InfluenceDriver
        drivers = InfluenceDriver.objects.filter(
            influence_score__sampling_run=sampling_run,
            influence_score__brand=brand,
            influence_score__level__in=['dimension', 'stage'],
        ).values_list(
            'influence_score__level',
            'influence_score__level_ref_id',
            'framing',
            'omission_flag',
        )

        grouped = defaultdict(lambda: defaultdict(int))
        totals = defaultdict(int)
        for level, ref_id, framing, omission_flag in drivers:
            key = (level, ref_id)
            grouped[key][framing] += 1
            if omission_flag:
                grouped[key]['omission'] += 1
            totals[key] += 1

        for key, counts in grouped.items():
            total = totals[key]
            result[key] = {
                'positive': _pct(counts.get('positive', 0), total),
                'negative': _pct(counts.get('negative', 0), total),
                'cautious': _pct(counts.get('cautious', 0), total),
                'omission': _pct(counts.get('omission', 0), total),
            }

        return result

    # ------------------------------------------------------------------
    # 2. Competitor Trends
    # ------------------------------------------------------------------
    def _record_competitor_trends(self, sampling_run, brand):
        """
        Create CompetitorTrend records from CompetitorAnalysis for this run.
        Computes deltas from previous trend records.
        """
        analyses = CompetitorAnalysis.objects.filter(
            sampling_run=sampling_run,
            brand=brand,
        ).select_related('competitor')

        if not analyses.exists():
            return {'created': 0}

        # Get brand's SOV from signals
        brand_sov = self._compute_brand_sov(sampling_run, brand)

        # Get previous trends for delta computation
        previous_trends = self._get_previous_competitor_trends(brand, sampling_run)

        trends = []
        for analysis in analyses:
            comp_name = analysis.competitor.name
            prev = previous_trends.get(comp_name)

            # Compute sentiment percentages
            total_mentions = analysis.positive_mentions + analysis.neutral_mentions + analysis.negative_mentions
            pos_pct = _pct(analysis.positive_mentions, total_mentions)
            neg_pct = _pct(analysis.negative_mentions, total_mentions)
            neu_pct = _pct(analysis.neutral_mentions, total_mentions)

            # Compute deltas
            sov_delta = None
            win_rate_delta = None
            influence_delta = None
            if prev:
                sov_delta = analysis.share_of_voice - prev.share_of_voice
                win_rate_delta = analysis.win_rate - prev.win_rate
                influence_delta = analysis.competitor_influence_score - prev.influence_score

            # Sample contexts from sample_mentions (top 3)
            sample_contexts = []
            for mention in (analysis.sample_mentions or [])[:3]:
                if isinstance(mention, str):
                    sample_contexts.append(mention)
                elif isinstance(mention, dict):
                    sample_contexts.append(mention.get('text', mention.get('excerpt', str(mention))))

            trends.append(CompetitorTrend(
                brand=brand,
                competitor_name=comp_name,
                sampling_run=sampling_run,
                share_of_voice=analysis.share_of_voice,
                brand_share_of_voice=brand_sov,
                win_rate=analysis.win_rate,
                mention_rate=analysis.mention_rate,
                influence_score=analysis.competitor_influence_score,
                positive_pct=pos_pct,
                negative_pct=neg_pct,
                neutral_pct=neu_pct,
                sov_delta=sov_delta,
                win_rate_delta=win_rate_delta,
                influence_delta=influence_delta,
                stage_breakdown=analysis.stage_breakdown or {},
                sample_contexts=sample_contexts,
            ))

        # Delete any existing trends for this run+brand to allow re-runs
        CompetitorTrend.objects.filter(sampling_run=sampling_run, brand=brand).delete()
        CompetitorTrend.objects.bulk_create(trends)
        return {'created': len(trends)}

    def _compute_brand_sov(self, sampling_run, brand):
        """
        Compute brand's SOV using the same text-matching methodology as
        competitor SOV for a fair apples-to-apples comparison.

        Counts what percentage of completed responses contain the brand name
        (using regex word-boundary matching, same as CompetitorAnalysisService).
        """
        from app.sampling.models import SamplingPromptExecution
        from app.competitor.services import CompetitorAnalysisService

        executions = SamplingPromptExecution.objects.filter(
            sampling_run=sampling_run,
            status='completed',
            response_text__isnull=False,
        ).exclude(response_text='')

        total = executions.count()
        if not total:
            return _ZERO

        svc = CompetitorAnalysisService()
        brand_names = svc._get_brand_name_variations(brand.name)
        # Include brand aliases from metadata
        if brand.metadata and isinstance(brand.metadata, dict):
            for alias in brand.metadata.get('aliases', []):
                brand_names.extend(svc._get_brand_name_variations(alias))
        patterns = [svc._name_pattern(n) for n in brand_names]

        mentioned = 0
        for ex in executions.only('response_text'):
            text = ex.response_text.lower()
            if any(p.search(text) for p in patterns):
                mentioned += 1

        return _pct(mentioned, total)

    def _get_previous_competitor_trends(self, brand, current_run):
        """
        Get the most recent CompetitorTrend per competitor for this brand,
        excluding the current run.
        """
        previous = CompetitorTrend.objects.filter(
            brand=brand,
        ).exclude(
            sampling_run=current_run,
        ).order_by('competitor_name', '-created_at')

        result = {}
        for trend in previous:
            if trend.competitor_name not in result:
                result[trend.competitor_name] = trend
        return result

    # ------------------------------------------------------------------
    # 3. Run Summary
    # ------------------------------------------------------------------
    def _record_run_summary(self, sampling_run, brand):
        """
        Create a RunSummary with denormalized data for fast dashboard queries.
        """
        # Overall influence score
        overall = InfluenceScore.objects.filter(
            sampling_run=sampling_run,
            brand=brand,
            level='overall',
        ).first()

        if not overall:
            return {'created': 0}

        # Signal composition
        signals = DecisionSignal.objects.filter(
            sampling_run=sampling_run,
            brand=brand,
        )
        total_signals = signals.count()

        framing_counts = defaultdict(int)
        omission_count = 0
        for framing, omission_flag in signals.values_list('framing', 'omission_flag'):
            framing_counts[framing] += 1
            if omission_flag:
                omission_count += 1

        # Competitor summary
        analyses = CompetitorAnalysis.objects.filter(
            sampling_run=sampling_run,
            brand=brand,
        ).order_by('-share_of_voice')
        competitor_count = analyses.count()
        top_comp = analyses.first()

        # Brand SOV
        brand_sov = self._compute_brand_sov(sampling_run, brand)

        # Vulnerabilities
        vuln_total = PromptVulnerability.objects.filter(
            sampling_run=sampling_run, brand=brand
        ).count()
        vuln_critical = PromptVulnerability.objects.filter(
            sampling_run=sampling_run, brand=brand, severity='critical'
        ).count()

        # Stage scores
        stage_scores_qs = InfluenceScore.objects.filter(
            sampling_run=sampling_run,
            brand=brand,
            level='stage',
        )
        stage_scores = {}
        for s in stage_scores_qs:
            stage_scores[s.level_ref_name] = {
                'score': float(s.normalized_score),
                'delta': float(s.delta) if s.delta is not None else None,
                'direction': s.direction,
            }

        # Strongest/weakest dimensions
        dimensions = InfluenceScore.objects.filter(
            sampling_run=sampling_run,
            brand=brand,
            level='dimension',
        ).order_by('-normalized_score')

        strongest = dimensions.first()
        weakest = dimensions.last() if dimensions.exists() else None

        # Biggest gain/drop among dimensions
        gains = dimensions.filter(delta__isnull=False).order_by('-delta')
        drops = dimensions.filter(delta__isnull=False).order_by('delta')

        biggest_gain = {}
        if gains.exists() and gains.first().delta and gains.first().delta > 0:
            g = gains.first()
            biggest_gain = {'dimension': g.level_ref_name, 'delta': float(g.delta)}

        biggest_drop = {}
        if drops.exists() and drops.first().delta and drops.first().delta < 0:
            d = drops.first()
            biggest_drop = {'dimension': d.level_ref_name, 'delta': float(d.delta)}

        # Previous overall score
        previous_overall_score = None
        overall_delta = None
        if overall.previous_score is not None:
            prev_raw = float(overall.previous_score)
            previous_overall_score = _D(str(round((prev_raw + 1) * 50, 2)))
            overall_delta = overall.normalized_score - previous_overall_score

        # Delete existing to allow re-runs
        RunSummary.objects.filter(sampling_run=sampling_run, brand=brand).delete()

        summary = RunSummary.objects.create(
            brand=brand,
            sampling_run=sampling_run,
            overall_score=overall.normalized_score,
            previous_overall_score=previous_overall_score,
            overall_delta=overall_delta,
            overall_direction=overall.direction,
            total_signals=total_signals,
            positive_pct=_pct(framing_counts.get('positive', 0), total_signals),
            negative_pct=_pct(framing_counts.get('negative', 0), total_signals),
            cautious_pct=_pct(framing_counts.get('cautious', 0), total_signals),
            omission_pct=_pct(omission_count, total_signals),
            risk_flagged_pct=_pct(framing_counts.get('risk_flagged', 0), total_signals),
            competitor_count=competitor_count,
            top_competitor=top_comp.competitor.name if top_comp else '',
            top_competitor_sov=top_comp.share_of_voice if top_comp else None,
            brand_sov=brand_sov,
            vulnerability_count=vuln_total,
            critical_vulnerabilities=vuln_critical,
            stage_scores=stage_scores,
            strongest_dimension=strongest.level_ref_name if strongest else '',
            weakest_dimension=weakest.level_ref_name if weakest else '',
            biggest_gain=biggest_gain,
            biggest_drop=biggest_drop,
        )
        return {'created': 1, 'overall_score': float(summary.overall_score)}

    # ------------------------------------------------------------------
    # 4. Category Benchmarks
    # ------------------------------------------------------------------
    def _update_category_benchmarks(self, brand):
        """
        Update CategoryBenchmark records for the brand's industry.
        Aggregates latest DimensionTrend scores across all brands in the same industry.
        """
        industry = brand.industry
        if not industry:
            return {'updated': 0}

        specific_category = getattr(brand, 'specific_category', '') or ''

        # Get all brands in this industry
        from app.brand.models import Brand
        industry_brands = Brand.objects.filter(industry=industry)
        brand_ids = list(industry_brands.values_list('id', flat=True))

        if not brand_ids:
            return {'updated': 0}

        # For each brand, get the latest DimensionTrend per (level, stage, dimension)
        # by finding the most recent sampling_run for each brand
        latest_trends = self._get_latest_trends_per_brand(brand_ids)

        if not latest_trends:
            return {'updated': 0}

        # Group by (level, stage_name, dimension_name) and collect scores
        grouped = defaultdict(list)
        for trend in latest_trends:
            key = (trend.level, trend.stage_name, trend.dimension_name)
            grouped[key].append(trend.normalized_score)

        # Competitor landscape: aggregate from latest CompetitorTrends
        competitor_data = self._aggregate_competitor_landscape(brand_ids)

        updated = 0
        for (level, stage_name, dimension_name), scores in grouped.items():
            scores_sorted = sorted(scores)
            n = len(scores_sorted)

            # Count distinct runs contributing
            run_count_for_key = DimensionTrend.objects.filter(
                brand_id__in=brand_ids,
                level=level,
                stage_name=stage_name,
                dimension_name=dimension_name,
            ).values('sampling_run').distinct().count()

            CategoryBenchmark.objects.update_or_create(
                industry=industry,
                specific_category=specific_category,
                level=level,
                stage_name=stage_name,
                dimension_name=dimension_name,
                defaults={
                    'avg_score': sum(scores_sorted) / n,
                    'median_score': _percentile(scores_sorted, 50),
                    'p25_score': _percentile(scores_sorted, 25),
                    'p75_score': _percentile(scores_sorted, 75),
                    'min_score': scores_sorted[0],
                    'max_score': scores_sorted[-1],
                    'sample_size': n,
                    'run_count': run_count_for_key,
                    'top_competitors': competitor_data.get('top_competitors', []),
                    'avg_competitor_count': competitor_data.get('avg_competitor_count', _ZERO),
                    'high_performer_patterns': self._identify_high_performer_patterns(
                        brand_ids, level, stage_name, dimension_name, scores_sorted
                    ),
                },
            )
            updated += 1

        return {'updated': updated}

    def _get_latest_trends_per_brand(self, brand_ids):
        """
        For each brand, get DimensionTrend records from their most recent sampling run.
        """
        from django.db.models import Max, Subquery, OuterRef

        # Find each brand's latest created_at in DimensionTrend
        latest_dates = (
            DimensionTrend.objects
            .filter(brand_id__in=brand_ids)
            .values('brand_id')
            .annotate(latest_date=Max('created_at'))
        )

        # Build filter: get the trend with the latest created_at per brand,
        # then use its sampling_run_id
        q = Q()
        for entry in latest_dates:
            # Find the sampling_run for this brand's latest trend
            latest_trend = DimensionTrend.objects.filter(
                brand_id=entry['brand_id'],
                created_at=entry['latest_date'],
            ).values_list('sampling_run_id', flat=True).first()
            if latest_trend:
                q |= Q(brand_id=entry['brand_id'], sampling_run_id=latest_trend)

        if not q:
            return []

        return list(DimensionTrend.objects.filter(q))

    def _aggregate_competitor_landscape(self, brand_ids):
        """Aggregate competitor data across brands in an industry."""
        from django.db.models import Max, Count

        # Get latest CompetitorTrend per brand (use created_at since sampling_run is UUID)
        latest_dates = (
            CompetitorTrend.objects
            .filter(brand_id__in=brand_ids)
            .values('brand_id')
            .annotate(latest_date=Max('created_at'))
        )

        q = Q()
        for entry in latest_dates:
            latest_trend = CompetitorTrend.objects.filter(
                brand_id=entry['brand_id'],
                created_at=entry['latest_date'],
            ).values_list('sampling_run_id', flat=True).first()
            if latest_trend:
                q |= Q(brand_id=entry['brand_id'], sampling_run_id=latest_trend)

        if not q:
            return {'top_competitors': [], 'avg_competitor_count': _ZERO}

        trends = CompetitorTrend.objects.filter(q)

        # Count competitors per brand
        comps_per_brand = trends.values('brand_id').annotate(cnt=Count('competitor_name'))
        avg_count = _ZERO
        if comps_per_brand:
            total = sum(e['cnt'] for e in comps_per_brand)
            avg_count = _D(str(total)) / _D(str(len(comps_per_brand)))

        # Aggregate top competitors
        comp_stats = defaultdict(lambda: {'sov_sum': _ZERO, 'count': 0})
        for t in trends:
            comp_stats[t.competitor_name]['sov_sum'] += t.share_of_voice
            comp_stats[t.competitor_name]['count'] += 1

        top_competitors = []
        for name, stats in sorted(comp_stats.items(), key=lambda x: -float(x[1]['sov_sum'])):
            avg_sov = stats['sov_sum'] / stats['count'] if stats['count'] else _ZERO
            top_competitors.append({
                'name': name,
                'avg_sov': float(avg_sov),
                'frequency': stats['count'],
            })
        top_competitors = top_competitors[:10]

        return {
            'top_competitors': top_competitors,
            'avg_competitor_count': avg_count.quantize(_D('0.01')),
        }

    def _identify_high_performer_patterns(self, brand_ids, level, stage_name, dimension_name, scores_sorted):
        """Identify common traits of top-quartile brands for a given benchmark."""
        if len(scores_sorted) < 4:
            return []

        p75 = _percentile(scores_sorted, 75)

        # Find brands scoring above p75 for this dimension
        high_performers = DimensionTrend.objects.filter(
            brand_id__in=brand_ids,
            level=level,
            stage_name=stage_name,
            dimension_name=dimension_name,
            normalized_score__gte=p75,
        ).select_related('brand')

        # Extract patterns from high performers
        patterns = []
        industries = defaultdict(int)
        sizes = defaultdict(int)
        pricing = defaultdict(int)

        seen_brands = set()
        for trend in high_performers:
            if trend.brand_id in seen_brands:
                continue
            seen_brands.add(trend.brand_id)
            if hasattr(trend.brand, 'company_size') and trend.brand.company_size:
                sizes[trend.brand.company_size] += 1
            if hasattr(trend.brand, 'pricing_tier') and trend.brand.pricing_tier:
                pricing[trend.brand.pricing_tier] += 1

        if sizes:
            top_size = max(sizes.items(), key=lambda x: x[1])
            if top_size[1] > 1:
                patterns.append(f"Most top performers are {top_size[0]}-sized companies")

        if pricing:
            top_pricing = max(pricing.items(), key=lambda x: x[1])
            if top_pricing[1] > 1:
                patterns.append(f"Most top performers use {top_pricing[0]} pricing")

        return patterns

    # ------------------------------------------------------------------
    # 5. Auto-create Narrative Snapshot
    # ------------------------------------------------------------------
    def _auto_create_narrative_snapshot(self, sampling_run, brand):
        """
        Auto-trigger NarrativeSnapshot creation, shift detection, and alerts.
        These services exist but were previously not auto-triggered.
        """
        snapshot = NarrativeTrackingService.create_snapshot(sampling_run, brand)
        shifts = NarrativeTrackingService.detect_shifts(brand, snapshot)

        # Get previous snapshot for alert comparison
        from app.analytics.models import NarrativeSnapshot
        previous = NarrativeSnapshot.objects.filter(
            brand=brand,
            snapshot_date__lt=snapshot.snapshot_date,
        ).first()

        alerts = AlertService.generate_alerts(sampling_run, brand, snapshot, previous)

        return {
            'snapshot_id': snapshot.id,
            'shifts': len(shifts),
            'alerts': len(alerts),
        }
