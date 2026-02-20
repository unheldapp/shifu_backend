"""
Category Drift Detection Service.

Provides comprehensive drift analysis between consecutive category scans.
Runs automatically after every scan completes, comparing the current scan
against the previous completed scan (regardless of time interval).

The drift service goes deeper than the basic deltas computed by the metrics
service.  It detects:

  - Brand movements  (new entrants, exits, rank changes)
  - Metric drift     (mention rate, FMS, SoV, sentiment per brand)
  - Narrative drift   (role shifts, stage presence changes)
  - Category-level signals (concentration via HHI, volatility index)
  - Prioritized alerts (HIGH / MEDIUM / LOW)
  - Natural-language power statements summarising the drift

No LLM calls -- pure computation and heuristics.
"""

import json
import logging
from dataclasses import dataclass, field, asdict
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from typing import Any, Dict, List, Optional

from app.category.models import (
    CategoryScan,
    CategoryBrandIndex,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_decimal(value: Any) -> Decimal:
    """Safely coerce *value* to a Decimal.  Returns ``Decimal('0')`` on failure."""
    if isinstance(value, Decimal):
        return value
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal('0')


def _pct_change(old: Decimal, new: Decimal) -> Optional[float]:
    """Percentage change from *old* to *new*.  Returns ``None`` when *old* is zero."""
    if old == 0:
        return None
    return float(((new - old) / abs(old)) * 100)


def _q2(value: Decimal) -> Decimal:
    """Quantise a Decimal to two decimal places."""
    return value.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


# ---------------------------------------------------------------------------
# DriftReport dataclass
# ---------------------------------------------------------------------------

@dataclass
class DriftReport:
    """Complete drift analysis between two consecutive category scans."""

    scan_id: str
    previous_scan_id: Optional[str] = None
    days_between_scans: Optional[float] = None

    # Brand movement
    new_entrants: List[dict] = field(default_factory=list)
    exits: List[dict] = field(default_factory=list)
    rank_movements: List[dict] = field(default_factory=list)

    # Metric drift
    mention_rate_drift: List[dict] = field(default_factory=list)
    fms_drift: List[dict] = field(default_factory=list)
    sov_drift: List[dict] = field(default_factory=list)
    sentiment_drift: List[dict] = field(default_factory=list)

    # Narrative drift
    role_shifts: List[dict] = field(default_factory=list)
    stage_drift: List[dict] = field(default_factory=list)

    # Category-level signals
    concentration_change: dict = field(default_factory=dict)
    volatility_index: float = 0.0

    # Alerts
    alerts: List[dict] = field(default_factory=list)

    # Summary
    summary: dict = field(default_factory=dict)

    # ------------------------------------------------------------------
    def to_dict(self) -> dict:
        """Serialise the report to a plain dict (JSON-safe)."""
        return asdict(self)


# ---------------------------------------------------------------------------
# CategoryDriftService
# ---------------------------------------------------------------------------

class CategoryDriftService:
    """
    Comprehensive drift analysis between consecutive category scans.

    Usage::

        service = CategoryDriftService()
        report  = service.compute_drift(scan)
        service.persist_drift_report(scan, report)
    """

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def compute_drift(self, scan: CategoryScan) -> DriftReport:
        """
        Compute comprehensive drift from the previous completed scan.

        Called automatically after metrics computation.  Returns a
        ``DriftReport`` with all drift signals.
        """
        logger.info(
            "Computing drift for scan %s (category=%s)",
            scan.id, scan.category.name,
        )

        report = DriftReport(scan_id=str(scan.id))

        # Load current brand indices
        current_indices = list(
            CategoryBrandIndex.objects.filter(scan=scan).order_by('rank')
        )

        if not current_indices:
            logger.warning(
                "No CategoryBrandIndex records for scan %s -- returning baseline report",
                scan.id,
            )
            report.summary = self._generate_summary(report, is_baseline=True)
            return report

        # Find previous scan
        previous_scan = self._find_previous_scan(scan)

        if previous_scan is None:
            # First scan -- generate a baseline report
            logger.info(
                "No previous scan for category '%s' -- generating baseline drift report",
                scan.category.name,
            )
            concentration = self._compute_concentration(current_indices)
            report.concentration_change = {
                'current': concentration,
                'previous': None,
                'hhi_delta': None,
                'top3_share_delta': None,
            }
            report.new_entrants = [
                {
                    'brand': idx.brand_name,
                    'mention_rate': float(idx.mention_rate),
                    'rank': idx.rank,
                }
                for idx in current_indices
            ]
            # Generate baseline alerts for notable brands
            report.alerts = self._generate_baseline_alerts(current_indices)
            report.summary = self._generate_summary(report, is_baseline=True)
            return report

        # We have a previous scan -- full drift analysis
        report.previous_scan_id = str(previous_scan.id)

        # Days between scans
        if scan.completed_at and previous_scan.completed_at:
            delta = scan.completed_at - previous_scan.completed_at
            report.days_between_scans = round(delta.total_seconds() / 86400, 2)
        elif scan.created_at and previous_scan.created_at:
            delta = scan.created_at - previous_scan.created_at
            report.days_between_scans = round(delta.total_seconds() / 86400, 2)

        previous_indices = list(
            CategoryBrandIndex.objects.filter(scan=previous_scan).order_by('rank')
        )

        logger.info(
            "Comparing scan %s (%d brands) against previous scan %s (%d brands), "
            "%.1f days apart",
            scan.id, len(current_indices),
            previous_scan.id, len(previous_indices),
            report.days_between_scans or 0,
        )

        # -- Brand movements -------------------------------------------
        movements = self._compute_brand_movements(current_indices, previous_indices)
        report.new_entrants = movements['new_entrants']
        report.exits = movements['exits']
        report.rank_movements = movements['rank_movements']

        # -- Metric drift ----------------------------------------------
        metric_drift = self._compute_metric_drift(current_indices, previous_indices)
        report.mention_rate_drift = metric_drift['mention_rate']
        report.fms_drift = metric_drift['fms']
        report.sov_drift = metric_drift['sov']
        report.sentiment_drift = metric_drift['sentiment']

        # -- Narrative drift -------------------------------------------
        report.role_shifts = self._compute_role_shifts(current_indices, previous_indices)
        report.stage_drift = self._compute_stage_drift(current_indices, previous_indices)

        # -- Category-level signals ------------------------------------
        current_concentration = self._compute_concentration(current_indices)
        previous_concentration = self._compute_concentration(previous_indices)
        report.concentration_change = {
            'current': current_concentration,
            'previous': previous_concentration,
            'hhi_delta': round(
                current_concentration['hhi'] - previous_concentration['hhi'], 2
            ),
            'top3_share_delta': round(
                current_concentration['top3_share'] - previous_concentration['top3_share'], 2
            ),
        }

        report.volatility_index = self._compute_volatility(current_indices, previous_indices)

        # -- Alerts ----------------------------------------------------
        report.alerts = self._generate_alerts(
            movements=movements,
            metric_drift=metric_drift,
            role_shifts=report.role_shifts,
            concentration=report.concentration_change,
            volatility=report.volatility_index,
        )

        # -- Summary ---------------------------------------------------
        report.summary = self._generate_summary(report)

        logger.info(
            "Drift computation complete for scan %s: %d alerts generated",
            scan.id, len(report.alerts),
        )

        return report

    # ------------------------------------------------------------------
    # Persistence helpers
    # ------------------------------------------------------------------

    @staticmethod
    def persist_drift_report(scan: CategoryScan, report: DriftReport) -> None:
        """Store the drift report in the scan's ``metadata`` field under key ``'drift_report'``."""
        metadata = scan.metadata if isinstance(scan.metadata, dict) else {}
        metadata['drift_report'] = report.to_dict()
        scan.metadata = metadata
        scan.save(update_fields=['metadata', 'updated_at'])
        logger.info("Persisted drift report for scan %s", scan.id)

    @staticmethod
    def get_drift_report(scan: CategoryScan) -> Optional[DriftReport]:
        """Retrieve a previously computed drift report from the scan's metadata."""
        metadata = scan.metadata if isinstance(scan.metadata, dict) else {}
        data = metadata.get('drift_report')
        if data is None:
            return None
        try:
            return DriftReport(**data)
        except (TypeError, KeyError) as exc:
            logger.warning(
                "Failed to deserialise drift report for scan %s: %s",
                scan.id, exc,
            )
            return None

    # ------------------------------------------------------------------
    # Internal: find previous scan
    # ------------------------------------------------------------------

    @staticmethod
    def _find_previous_scan(scan: CategoryScan) -> Optional[CategoryScan]:
        """
        Get the previous completed scan for the same category.

        Orders by ``completed_at`` descending, falling back to ``created_at``.
        Excludes the current scan.
        """
        return (
            CategoryScan.objects
            .filter(
                category=scan.category,
                status='completed',
            )
            .exclude(id=scan.id)
            .order_by('-completed_at', '-created_at')
            .first()
        )

    # ------------------------------------------------------------------
    # Internal: brand movements
    # ------------------------------------------------------------------

    def _compute_brand_movements(
        self,
        current_indices: List[CategoryBrandIndex],
        previous_indices: List[CategoryBrandIndex],
    ) -> dict:
        """
        Detect new entrants, exits, and rank movements between two scans.

        Returns::

            {
                'new_entrants': [{brand, mention_rate, rank}],
                'exits':        [{brand, old_mention_rate, old_rank}],
                'rank_movements': [{brand, old_rank, new_rank, direction, magnitude}],
            }
        """
        current_map = self._build_brand_map(current_indices)
        previous_map = self._build_brand_map(previous_indices)

        current_keys = set(current_map.keys())
        previous_keys = set(previous_map.keys())

        # New entrants
        new_entrants = []
        for key in sorted(current_keys - previous_keys):
            idx = current_map[key]
            new_entrants.append({
                'brand': idx.brand_name,
                'mention_rate': float(idx.mention_rate),
                'rank': idx.rank,
            })
        # Sort by mention_rate descending (most notable first)
        new_entrants.sort(key=lambda x: x['mention_rate'], reverse=True)

        # Exits
        exits = []
        for key in sorted(previous_keys - current_keys):
            idx = previous_map[key]
            exits.append({
                'brand': idx.brand_name,
                'old_mention_rate': float(idx.mention_rate),
                'old_rank': idx.rank,
            })
        exits.sort(key=lambda x: x['old_mention_rate'], reverse=True)

        # Rank movements (common brands only)
        rank_movements = []
        for key in current_keys & previous_keys:
            curr = current_map[key]
            prev = previous_map[key]
            old_rank = prev.rank
            new_rank = curr.rank
            if old_rank != new_rank:
                magnitude = abs(old_rank - new_rank)
                if new_rank < old_rank:
                    direction = 'up'
                else:
                    direction = 'down'
                rank_movements.append({
                    'brand': curr.brand_name,
                    'old_rank': old_rank,
                    'new_rank': new_rank,
                    'direction': direction,
                    'magnitude': magnitude,
                })
        # Sort by magnitude descending
        rank_movements.sort(key=lambda x: x['magnitude'], reverse=True)

        return {
            'new_entrants': new_entrants,
            'exits': exits,
            'rank_movements': rank_movements,
        }

    # ------------------------------------------------------------------
    # Internal: metric drift
    # ------------------------------------------------------------------

    def _compute_metric_drift(
        self,
        current_indices: List[CategoryBrandIndex],
        previous_indices: List[CategoryBrandIndex],
    ) -> dict:
        """
        Per-brand delta computation for the four core metrics:
        mention_rate, first_mention_share, share_of_voice, sentiment.

        Returns dict with keys ``mention_rate``, ``fms``, ``sov``, ``sentiment``,
        each containing a list of per-brand drift dicts.
        """
        current_map = self._build_brand_map(current_indices)
        previous_map = self._build_brand_map(previous_indices)
        common_keys = set(current_map.keys()) & set(previous_map.keys())

        mention_rate_drift: List[dict] = []
        fms_drift: List[dict] = []
        sov_drift: List[dict] = []
        sentiment_drift: List[dict] = []

        for key in common_keys:
            curr = current_map[key]
            prev = previous_map[key]
            brand = curr.brand_name

            # Mention rate
            mr_old = _to_decimal(prev.mention_rate)
            mr_new = _to_decimal(curr.mention_rate)
            mr_delta = _q2(mr_new - mr_old)
            mention_rate_drift.append({
                'brand': brand,
                'old': float(mr_old),
                'new': float(mr_new),
                'delta': float(mr_delta),
                'pct_change': _pct_change(mr_old, mr_new),
            })

            # First mention share
            fms_old = _to_decimal(prev.first_mention_share)
            fms_new = _to_decimal(curr.first_mention_share)
            fms_delta = _q2(fms_new - fms_old)
            fms_drift.append({
                'brand': brand,
                'old': float(fms_old),
                'new': float(fms_new),
                'delta': float(fms_delta),
                'pct_change': _pct_change(fms_old, fms_new),
            })

            # Share of voice
            sov_old = _to_decimal(prev.share_of_voice)
            sov_new = _to_decimal(curr.share_of_voice)
            sov_delta = _q2(sov_new - sov_old)
            sov_drift.append({
                'brand': brand,
                'old': float(sov_old),
                'new': float(sov_new),
                'delta': float(sov_delta),
                'pct_change': _pct_change(sov_old, sov_new),
            })

            # Sentiment
            sent_old = _to_decimal(prev.avg_sentiment_score)
            sent_new = _to_decimal(curr.avg_sentiment_score)
            sent_delta = _q2(sent_new - sent_old)
            sentiment_drift.append({
                'brand': brand,
                'old': float(sent_old),
                'new': float(sent_new),
                'delta': float(sent_delta),
                'pct_change': _pct_change(sent_old, sent_new),
            })

        # Sort each list by absolute delta descending (biggest movers first)
        mention_rate_drift.sort(key=lambda x: abs(x['delta']), reverse=True)
        fms_drift.sort(key=lambda x: abs(x['delta']), reverse=True)
        sov_drift.sort(key=lambda x: abs(x['delta']), reverse=True)
        sentiment_drift.sort(key=lambda x: abs(x['delta']), reverse=True)

        return {
            'mention_rate': mention_rate_drift,
            'fms': fms_drift,
            'sov': sov_drift,
            'sentiment': sentiment_drift,
        }

    # ------------------------------------------------------------------
    # Internal: role shifts
    # ------------------------------------------------------------------

    def _compute_role_shifts(
        self,
        current_indices: List[CategoryBrandIndex],
        previous_indices: List[CategoryBrandIndex],
    ) -> List[dict]:
        """
        Detect brands that changed dominant role between scans.

        Uses the ``dominant_role`` property from ``CategoryBrandIndex`` which
        returns the role with the highest count (recommended, compared,
        warned_against, listed).

        Returns list of::

            {brand, old_role, new_role, old_rank, new_rank}
        """
        current_map = self._build_brand_map(current_indices)
        previous_map = self._build_brand_map(previous_indices)
        common_keys = set(current_map.keys()) & set(previous_map.keys())

        shifts: List[dict] = []
        for key in common_keys:
            curr = current_map[key]
            prev = previous_map[key]
            old_role = prev.dominant_role
            new_role = curr.dominant_role
            if old_role != new_role:
                shifts.append({
                    'brand': curr.brand_name,
                    'old_role': old_role,
                    'new_role': new_role,
                    'old_rank': prev.rank,
                    'new_rank': curr.rank,
                })

        # Sort by new rank (most prominent brands first)
        shifts.sort(key=lambda x: x['new_rank'])
        return shifts

    # ------------------------------------------------------------------
    # Internal: stage drift
    # ------------------------------------------------------------------

    def _compute_stage_drift(
        self,
        current_indices: List[CategoryBrandIndex],
        previous_indices: List[CategoryBrandIndex],
    ) -> List[dict]:
        """
        Detect brands gaining or losing presence in specific buyer journey stages.

        Compares the ``stage_metrics`` JSON field between scans.  A brand
        "gained" a stage if it has stage metrics now but did not before (or
        its stage mention_rate went up materially).  It "lost" a stage if
        the reverse is true.

        Returns list of::

            {brand, stage, direction: 'gained'|'lost'|'increased'|'decreased',
             old_mention_rate, new_mention_rate, delta}
        """
        current_map = self._build_brand_map(current_indices)
        previous_map = self._build_brand_map(previous_indices)
        common_keys = set(current_map.keys()) & set(previous_map.keys())

        STAGES = ['awareness', 'consideration', 'comparison', 'trust_risk', 'conversion']
        THRESHOLD = 3.0  # Minimum mention_rate change (%) to report

        drift_records: List[dict] = []

        for key in common_keys:
            curr = current_map[key]
            prev = previous_map[key]
            curr_stages = curr.stage_metrics if isinstance(curr.stage_metrics, dict) else {}
            prev_stages = prev.stage_metrics if isinstance(prev.stage_metrics, dict) else {}

            for stage in STAGES:
                curr_data = curr_stages.get(stage)
                prev_data = prev_stages.get(stage)

                curr_mr = float(curr_data.get('mention_rate', 0)) if curr_data else 0.0
                prev_mr = float(prev_data.get('mention_rate', 0)) if prev_data else 0.0

                delta = curr_mr - prev_mr

                if prev_mr == 0 and curr_mr > 0:
                    direction = 'gained'
                elif prev_mr > 0 and curr_mr == 0:
                    direction = 'lost'
                elif delta >= THRESHOLD:
                    direction = 'increased'
                elif delta <= -THRESHOLD:
                    direction = 'decreased'
                else:
                    continue  # No material change

                drift_records.append({
                    'brand': curr.brand_name,
                    'stage': stage,
                    'direction': direction,
                    'old_mention_rate': round(prev_mr, 2),
                    'new_mention_rate': round(curr_mr, 2),
                    'delta': round(delta, 2),
                })

        # Sort by absolute delta descending
        drift_records.sort(key=lambda x: abs(x['delta']), reverse=True)
        return drift_records

    # ------------------------------------------------------------------
    # Internal: concentration (HHI)
    # ------------------------------------------------------------------

    @staticmethod
    def _compute_concentration(indices: List[CategoryBrandIndex]) -> dict:
        """
        Calculate market concentration from share_of_voice values.

        Returns::

            {
                'hhi': float,          # Herfindahl-Hirschman Index (0-10000)
                'top3_share': float,   # Sum of top 3 SoV percentages
                'is_concentrated': bool # HHI > 2500
            }
        """
        if not indices:
            return {'hhi': 0.0, 'top3_share': 0.0, 'is_concentrated': False}

        # SoV values are already 0-100 percentages
        sov_values = sorted(
            [float(idx.share_of_voice) for idx in indices],
            reverse=True,
        )

        # HHI: sum of squared market shares (using percentage values)
        # e.g. if one brand has 50% SoV, HHI contribution = 50^2 = 2500
        hhi = sum(s ** 2 for s in sov_values)

        # Top 3 share
        top3_share = sum(sov_values[:3])

        return {
            'hhi': round(hhi, 2),
            'top3_share': round(top3_share, 2),
            'is_concentrated': hhi > 2500,
        }

    # ------------------------------------------------------------------
    # Internal: volatility
    # ------------------------------------------------------------------

    def _compute_volatility(
        self,
        current_indices: List[CategoryBrandIndex],
        previous_indices: List[CategoryBrandIndex],
    ) -> float:
        """
        Compute category volatility index.

        Defined as the average absolute mention_rate change across all
        common brands.  Higher values indicate a more volatile category
        where brand positions are shifting rapidly.

        Returns a float (0 = perfectly stable).
        """
        current_map = self._build_brand_map(current_indices)
        previous_map = self._build_brand_map(previous_indices)
        common_keys = set(current_map.keys()) & set(previous_map.keys())

        if not common_keys:
            return 0.0

        total_abs_change = 0.0
        for key in common_keys:
            curr_mr = float(current_map[key].mention_rate)
            prev_mr = float(previous_map[key].mention_rate)
            total_abs_change += abs(curr_mr - prev_mr)

        volatility = total_abs_change / len(common_keys)
        return round(volatility, 4)

    # ------------------------------------------------------------------
    # Internal: alerts
    # ------------------------------------------------------------------

    def _generate_alerts(
        self,
        movements: dict,
        metric_drift: dict,
        role_shifts: List[dict],
        concentration: dict,
        volatility: float,
    ) -> List[dict]:
        """
        Generate prioritized alerts from drift signals.

        Severity levels:
            HIGH:   Brand exit with >10% mention rate, brand drops >5 ranks,
                    category concentration flip
            MEDIUM: New entrant with >5% mention rate, sentiment flip
                    (positive -> negative), role shift for top-5 brand
            LOW:    Minor rank changes, small metric movements
        """
        alerts: List[dict] = []

        # -- HIGH severity -----------------------------------------------

        # Brand exits with significant mention rate
        for exit_brand in movements.get('exits', []):
            if exit_brand.get('old_mention_rate', 0) > 10:
                alerts.append({
                    'severity': 'high',
                    'type': 'brand_exit',
                    'brand': exit_brand['brand'],
                    'message': (
                        f"{exit_brand['brand']} disappeared from the category "
                        f"(was at {exit_brand['old_mention_rate']:.1f}% mention rate, "
                        f"rank #{exit_brand['old_rank']})"
                    ),
                })

        # Brand drops more than 5 ranks
        for movement in movements.get('rank_movements', []):
            if movement['direction'] == 'down' and movement['magnitude'] > 5:
                alerts.append({
                    'severity': 'high',
                    'type': 'rank_drop',
                    'brand': movement['brand'],
                    'message': (
                        f"{movement['brand']} dropped {movement['magnitude']} ranks "
                        f"(#{movement['old_rank']} -> #{movement['new_rank']})"
                    ),
                })

        # Category concentration flip
        current_conc = concentration.get('current', {})
        previous_conc = concentration.get('previous', {})
        if current_conc and previous_conc:
            curr_concentrated = current_conc.get('is_concentrated', False)
            prev_concentrated = previous_conc.get('is_concentrated', False)
            if curr_concentrated != prev_concentrated:
                if curr_concentrated:
                    direction_msg = "became concentrated"
                else:
                    direction_msg = "became deconcentrated"
                alerts.append({
                    'severity': 'high',
                    'type': 'concentration_flip',
                    'brand': None,
                    'message': (
                        f"Category {direction_msg} "
                        f"(HHI: {previous_conc.get('hhi', 0):.0f} -> "
                        f"{current_conc.get('hhi', 0):.0f})"
                    ),
                })

        # -- MEDIUM severity ---------------------------------------------

        # New entrant with notable mention rate
        for entrant in movements.get('new_entrants', []):
            if entrant.get('mention_rate', 0) > 5:
                alerts.append({
                    'severity': 'medium',
                    'type': 'notable_new_entrant',
                    'brand': entrant['brand'],
                    'message': (
                        f"New entrant: {entrant['brand']} appeared with "
                        f"{entrant['mention_rate']:.1f}% mention rate "
                        f"(rank #{entrant['rank']})"
                    ),
                })

        # Sentiment flip (positive -> negative or vice versa)
        for drift_item in metric_drift.get('sentiment', []):
            old_sent = drift_item['old']
            new_sent = drift_item['new']
            # Positive to negative
            if old_sent > 0.2 and new_sent < -0.2:
                alerts.append({
                    'severity': 'medium',
                    'type': 'sentiment_flip_negative',
                    'brand': drift_item['brand'],
                    'message': (
                        f"{drift_item['brand']} sentiment flipped from positive "
                        f"({old_sent:+.2f}) to negative ({new_sent:+.2f})"
                    ),
                })
            # Negative to positive
            elif old_sent < -0.2 and new_sent > 0.2:
                alerts.append({
                    'severity': 'medium',
                    'type': 'sentiment_flip_positive',
                    'brand': drift_item['brand'],
                    'message': (
                        f"{drift_item['brand']} sentiment flipped from negative "
                        f"({old_sent:+.2f}) to positive ({new_sent:+.2f})"
                    ),
                })

        # Role shift for top-5 brands
        for shift in role_shifts:
            if shift.get('new_rank', 999) <= 5:
                alerts.append({
                    'severity': 'medium',
                    'type': 'role_shift',
                    'brand': shift['brand'],
                    'message': (
                        f"{shift['brand']} (rank #{shift['new_rank']}) changed dominant role "
                        f"from '{shift['old_role']}' to '{shift['new_role']}'"
                    ),
                })

        # -- LOW severity ------------------------------------------------

        # Minor rank changes (2-5 positions)
        for movement in movements.get('rank_movements', []):
            if 2 <= movement['magnitude'] <= 5:
                alerts.append({
                    'severity': 'low',
                    'type': 'rank_change',
                    'brand': movement['brand'],
                    'message': (
                        f"{movement['brand']} moved {movement['direction']} "
                        f"{movement['magnitude']} ranks "
                        f"(#{movement['old_rank']} -> #{movement['new_rank']})"
                    ),
                })

        # Small metric movements (mention rate change > 2% but < 10%)
        for drift_item in metric_drift.get('mention_rate', []):
            abs_delta = abs(drift_item['delta'])
            if 2.0 < abs_delta <= 10.0:
                direction = 'gained' if drift_item['delta'] > 0 else 'lost'
                alerts.append({
                    'severity': 'low',
                    'type': 'mention_rate_shift',
                    'brand': drift_item['brand'],
                    'message': (
                        f"{drift_item['brand']} {direction} "
                        f"{abs_delta:.1f}pp mention rate "
                        f"({drift_item['old']:.1f}% -> {drift_item['new']:.1f}%)"
                    ),
                })

        # Sort alerts: high first, then medium, then low
        severity_order = {'high': 0, 'medium': 1, 'low': 2}
        alerts.sort(key=lambda a: severity_order.get(a['severity'], 99))

        return alerts

    # ------------------------------------------------------------------
    # Internal: baseline alerts (first scan)
    # ------------------------------------------------------------------

    @staticmethod
    def _generate_baseline_alerts(indices: List[CategoryBrandIndex]) -> List[dict]:
        """
        Generate alerts for the very first scan (no previous data).

        Highlights notable brands discovered in the baseline.
        """
        alerts: List[dict] = []

        if not indices:
            return alerts

        # Top brand
        top = indices[0] if indices else None
        if top:
            alerts.append({
                'severity': 'medium',
                'type': 'baseline_leader',
                'brand': top.brand_name,
                'message': (
                    f"Baseline scan: {top.brand_name} leads the category "
                    f"with {float(top.mention_rate):.1f}% mention rate"
                ),
            })

        # Brands with very high mention rate (>30%)
        for idx in indices:
            if float(idx.mention_rate) > 30 and idx != top:
                alerts.append({
                    'severity': 'medium',
                    'type': 'baseline_dominant',
                    'brand': idx.brand_name,
                    'message': (
                        f"Baseline: {idx.brand_name} has a dominant "
                        f"{float(idx.mention_rate):.1f}% mention rate"
                    ),
                })

        # Category concentration alert
        sov_values = sorted(
            [float(idx.share_of_voice) for idx in indices], reverse=True,
        )
        hhi = sum(s ** 2 for s in sov_values)
        if hhi > 2500:
            alerts.append({
                'severity': 'low',
                'type': 'baseline_concentrated',
                'brand': None,
                'message': (
                    f"Baseline: Category is concentrated "
                    f"(HHI={hhi:.0f}, top-3 share={sum(sov_values[:3]):.1f}%)"
                ),
            })

        return alerts

    # ------------------------------------------------------------------
    # Internal: summary generation
    # ------------------------------------------------------------------

    def _generate_summary(
        self, report: DriftReport, is_baseline: bool = False,
    ) -> dict:
        """
        Generate natural-language power statements summarising the drift.

        Returns a dict with keys:
            - ``headline``: Single most important statement
            - ``statements``: List of power statements
            - ``stats``: Key numerical stats
        """
        statements: List[str] = []
        headline = ""

        if is_baseline:
            # First scan summary
            n_brands = len(report.new_entrants)
            if n_brands > 0:
                top_brand = report.new_entrants[0]
                headline = (
                    f"Baseline scan discovered {n_brands} brands -- "
                    f"{top_brand['brand']} leads with "
                    f"{top_brand['mention_rate']:.1f}% mention rate"
                )
                statements.append(headline)

                # List top 5 brands
                for entry in report.new_entrants[:5]:
                    statements.append(
                        f"{entry['brand']}: {entry['mention_rate']:.1f}% mention rate "
                        f"(rank #{entry['rank']})"
                    )
            else:
                headline = "Baseline scan completed with no brands discovered"
                statements.append(headline)

            concentration = report.concentration_change.get('current', {})
            if concentration:
                conc_label = "concentrated" if concentration.get('is_concentrated') else "fragmented"
                statements.append(
                    f"Category is {conc_label} "
                    f"(HHI: {concentration.get('hhi', 0):.0f}, "
                    f"top-3 share: {concentration.get('top3_share', 0):.1f}%)"
                )

            return {
                'headline': headline,
                'statements': statements,
                'stats': {
                    'brands_discovered': n_brands,
                    'is_baseline': True,
                },
            }

        # Full drift summary
        days_label = (
            f"in {report.days_between_scans:.0f} days"
            if report.days_between_scans
            else "since last scan"
        )

        # Biggest rank movers
        for movement in report.rank_movements[:3]:
            if movement['direction'] == 'down' and movement['magnitude'] >= 3:
                stmt = (
                    f"{movement['brand']} dropped from #{movement['old_rank']} "
                    f"to #{movement['new_rank']} {days_label}"
                )
                # Add mention rate context if available
                mr_item = next(
                    (d for d in report.mention_rate_drift if d['brand'] == movement['brand']),
                    None,
                )
                if mr_item and mr_item['delta'] != 0:
                    stmt += f", losing {abs(mr_item['delta']):.1f}% mention rate"
                statements.append(stmt)
            elif movement['direction'] == 'up' and movement['magnitude'] >= 3:
                stmt = (
                    f"{movement['brand']} rose from #{movement['old_rank']} "
                    f"to #{movement['new_rank']} {days_label}"
                )
                mr_item = next(
                    (d for d in report.mention_rate_drift if d['brand'] == movement['brand']),
                    None,
                )
                if mr_item and mr_item['delta'] != 0:
                    stmt += f", gaining {abs(mr_item['delta']):.1f}% mention rate"
                statements.append(stmt)

        # New entrants
        for entrant in report.new_entrants[:3]:
            statements.append(
                f"New entrant: {entrant['brand']} appeared in "
                f"{entrant['mention_rate']:.0f}% of prompts -- no previous data"
            )

        # Exits
        for exit_brand in report.exits[:3]:
            statements.append(
                f"{exit_brand['brand']} disappeared from the category "
                f"(was at {exit_brand['old_mention_rate']:.1f}% mention rate)"
            )

        # Concentration change
        conc = report.concentration_change
        if conc.get('top3_share_delta') is not None and abs(conc['top3_share_delta']) >= 2:
            current_conc = conc.get('current', {})
            direction = "increased" if conc['top3_share_delta'] > 0 else "decreased"
            statements.append(
                f"Category concentration {direction} by "
                f"{abs(conc['top3_share_delta']):.1f}% -- "
                f"top 3 brands now control "
                f"{current_conc.get('top3_share', 0):.1f}% of voice"
            )

        # Role shifts
        for shift in report.role_shifts[:2]:
            statements.append(
                f"{shift['brand']} shifted from '{shift['old_role']}' to "
                f"'{shift['new_role']}' role"
            )

        # Headline: pick the most impactful statement
        if statements:
            headline = statements[0]
        else:
            headline = f"Minimal drift detected {days_label}"
            statements.append(headline)

        return {
            'headline': headline,
            'statements': statements,
            'stats': {
                'days_between_scans': report.days_between_scans,
                'new_entrants': len(report.new_entrants),
                'exits': len(report.exits),
                'rank_movements': len(report.rank_movements),
                'role_shifts': len(report.role_shifts),
                'volatility_index': report.volatility_index,
                'total_alerts': len(report.alerts),
                'high_alerts': sum(1 for a in report.alerts if a['severity'] == 'high'),
                'medium_alerts': sum(1 for a in report.alerts if a['severity'] == 'medium'),
                'low_alerts': sum(1 for a in report.alerts if a['severity'] == 'low'),
                'is_baseline': False,
            },
        }

    # ------------------------------------------------------------------
    # Utility
    # ------------------------------------------------------------------

    @staticmethod
    def _build_brand_map(
        indices: List[CategoryBrandIndex],
    ) -> Dict[str, CategoryBrandIndex]:
        """
        Build a case-insensitive brand name -> CategoryBrandIndex map.

        If duplicates exist (shouldn't for a single scan), the first
        occurrence wins.
        """
        brand_map: Dict[str, CategoryBrandIndex] = {}
        for idx in indices:
            key = idx.brand_name.strip().lower()
            if key not in brand_map:
                brand_map[key] = idx
        return brand_map
