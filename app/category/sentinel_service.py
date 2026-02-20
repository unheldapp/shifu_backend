"""
Sentinel Prompts Service — lightweight category drift detection.

Full category scans run 2000-3000 prompts and cost ~$1.50-6.00 per run.
Sentinel scans are lightweight monitoring runs: 20-30 high-signal prompts
per category that can detect drift quickly.  When a sentinel detects
significant drift (>15% change in key metrics), it flags that a full
re-scan is needed.

Cost per sentinel scan: ~$0.02-0.05 (25 prompts x gpt-4o-mini).

Usage:
    service = SentinelService()

    # Select sentinel prompts (deterministic)
    prompts = service.select_sentinel_prompts(category, count=25)

    # Run a sentinel scan and get the report
    scan = service.run_sentinel_scan(category, model='gpt-4o-mini')

    # Check if a full scan is needed
    report = service.compare_with_baseline(scan)
    if service.should_trigger_full_scan(report):
        # Trigger full scan ...

    # Get recent sentinel history
    history = service.get_sentinel_history(category, limit=20)
"""

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional

from django.db import models
from django.utils import timezone

from app.category.models import (
    CategoryBrandIndex,
    CategoryBrandMention,
    CategoryProfile,
    CategoryPrompt,
    CategoryScan,
    CategoryScanExecution,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# SentinelReport dataclass
# ---------------------------------------------------------------------------

@dataclass
class SentinelReport:
    """
    Result of comparing a sentinel scan against its baseline (last full scan).

    Contains per-brand drift data, new/missing brand lists, and a
    trigger flag indicating whether a full re-scan is warranted.
    """

    sentinel_scan_id: str
    baseline_scan_id: Optional[str]
    category_name: str
    timestamp: str

    brands_detected: int
    brands_in_baseline: int
    new_brands: List[str]
    missing_brands: List[str]  # In baseline but not in sentinel

    brand_drift: List[dict]  # [{brand, baseline_mr, sentinel_mr, delta, baseline_rank, sentinel_rank}]

    top_brand_changed: bool
    baseline_top_brand: Optional[str]
    sentinel_top_brand: Optional[str]

    max_drift: float  # Largest absolute mention_rate change
    trigger_full_scan: bool  # Whether drift exceeds threshold

    summary: str  # Human-readable summary


# ---------------------------------------------------------------------------
# Sentinel stages — must match CategoryPrompt.STAGE_CHOICES
# ---------------------------------------------------------------------------

_STAGES = ['awareness', 'consideration', 'comparison', 'trust_risk', 'conversion']


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class SentinelService:
    """
    Manages sentinel (lightweight) category scans for drift detection.

    Sentinel scans use a small, deterministic subset of the category's
    prompt library (20-30 prompts) to cheaply measure whether the brand
    landscape has shifted since the last full scan.
    """

    # ================================================================
    # 1. select_sentinel_prompts
    # ================================================================

    def select_sentinel_prompts(
        self,
        category: CategoryProfile,
        count: int = 25,
    ) -> List[CategoryPrompt]:
        """
        Select the most signal-rich prompts from a category's prompt library.

        Selection is deterministic: given the same prompt library state, the
        same prompts are returned every time.  This ensures consistent
        measurement across sentinel scans.

        Selection criteria (in priority order):
            a. Include at least 1 prompt per buyer journey stage (5 minimum)
            b. Prefer 'canonical' role prompts (most stable for measurement)
            c. Prefer 'compare' and 'decide' intent types (most likely to
               name brands)
            d. Include the top prompt from each dimension (highest
               confidence_score)
            e. Balance across stages (``count / 5`` per stage for ``count``
               total)

        If the category has fewer than ``count`` active prompts, all of them
        are returned.

        Args:
            category: The CategoryProfile to select prompts for.
            count:    Target number of sentinel prompts (default 25).

        Returns:
            A list of CategoryPrompt instances (deterministic ordering).
        """
        all_prompts = list(
            CategoryPrompt.objects.filter(
                category=category,
                is_active=True,
            ).order_by('-confidence_score', 'stage', 'dimension', 'pk')
        )

        if len(all_prompts) <= count:
            logger.info(
                "Category '%s' has %d active prompts (<= sentinel count %d) "
                "-- returning all.",
                category.name, len(all_prompts), count,
            )
            return all_prompts

        # ----- Phase 1: group by stage ------------------------------------
        by_stage: Dict[str, List[CategoryPrompt]] = defaultdict(list)
        for p in all_prompts:
            by_stage[p.stage].append(p)

        selected_ids: set = set()
        selected: List[CategoryPrompt] = []

        def _add(prompt: CategoryPrompt) -> bool:
            """Add a prompt to the selection if not already present."""
            if prompt.pk in selected_ids:
                return False
            selected_ids.add(prompt.pk)
            selected.append(prompt)
            return True

        # ----- Phase 2: guarantee at least 1 per stage --------------------
        for stage in _STAGES:
            stage_prompts = by_stage.get(stage, [])
            if not stage_prompts:
                continue
            # Pick the best canonical prompt for this stage
            best = self._best_prompt(stage_prompts)
            _add(best)

        # ----- Phase 3: top prompt per dimension --------------------------
        dimensions_seen: set = set()
        for p in all_prompts:
            dim_key = (p.stage, p.dimension)
            if dim_key in dimensions_seen:
                continue
            dimensions_seen.add(dim_key)
            if len(selected) >= count:
                break
            _add(p)  # all_prompts is sorted by -confidence_score

        # ----- Phase 4: fill remaining slots, balanced across stages ------
        per_stage_target = max(count // len(_STAGES), 1)

        # Count how many we already have per stage
        stage_counts: Dict[str, int] = defaultdict(int)
        for p in selected:
            stage_counts[p.stage] += 1

        # Fill up stages that are under target
        for stage in _STAGES:
            if len(selected) >= count:
                break
            stage_prompts = by_stage.get(stage, [])
            needed = per_stage_target - stage_counts.get(stage, 0)
            if needed <= 0:
                continue
            for p in stage_prompts:
                if len(selected) >= count:
                    break
                if needed <= 0:
                    break
                if _add(p):
                    needed -= 1

        # ----- Phase 5: if still under count, add best remaining ----------
        if len(selected) < count:
            for p in all_prompts:
                if len(selected) >= count:
                    break
                _add(p)

        logger.info(
            "Selected %d sentinel prompts for category '%s' "
            "(stages: %s)",
            len(selected),
            category.name,
            dict(defaultdict(int, {
                p.stage: sum(1 for s in selected if s.stage == p.stage)
                for p in selected
            })),
        )

        return selected

    @staticmethod
    def _best_prompt(prompts: List[CategoryPrompt]) -> CategoryPrompt:
        """
        Pick the single best prompt from a list for sentinel use.

        Priority:
            1. canonical role
            2. compare / decide intent
            3. highest confidence_score
        """
        def _sort_key(p: CategoryPrompt):
            role_rank = 0 if p.prompt_role == 'canonical' else 1
            intent_rank = 0 if p.intent_type in ('compare', 'decide') else 1
            # Negate confidence so highest sorts first
            return (role_rank, intent_rank, -float(p.confidence_score), p.pk)

        return min(prompts, key=_sort_key)

    # ================================================================
    # 2. run_sentinel_scan
    # ================================================================

    def run_sentinel_scan(
        self,
        category: CategoryProfile,
        model: str = 'gpt-4o-mini',
    ) -> CategoryScan:
        """
        Execute a sentinel-type scan for a category.

        Pipeline:
            1. Select sentinel prompts
            2. Create a CategoryScan (scan_type='sentinel')
            3. Create CategoryScanExecution records for ONLY those prompts
            4. Execute via CategoryScanService
            5. Extract mentions (deterministic only -- no LLM, saves cost)
            6. Compute metrics
            7. Compare with baseline and store report in scan metadata

        Args:
            category: The CategoryProfile to scan.
            model:    AI model to use (default 'gpt-4o-mini').

        Returns:
            The completed CategoryScan instance.
        """
        # Lazy imports to avoid circular dependencies
        from app.category.extraction_service import CategoryExtractionService
        from app.category.metrics_service import CategoryMetricsService
        from app.category.scan_service import CategoryScanService

        scan_service = CategoryScanService()

        # --- Step 1: select sentinel prompts ---
        sentinel_prompts = self.select_sentinel_prompts(category)
        prompt_ids = [p.pk for p in sentinel_prompts]

        logger.info(
            "Starting sentinel scan for '%s' with %d prompts (model=%s)",
            category.name, len(sentinel_prompts), model,
        )

        # --- Step 2: create scan record ---
        scan = CategoryScan.objects.create(
            category=category,
            scan_type='sentinel',
            total_prompts=len(sentinel_prompts),
            model_used=model,
            metadata={
                'sentinel': True,
                'prompt_ids': prompt_ids,
                'category_name': category.name,
                'category_industry': category.industry,
                'prompt_roles': ['canonical', 'exploratory'],
            },
        )

        # --- Step 3: create execution records for sentinel prompts only ---
        executions = []
        for prompt in sentinel_prompts:
            executions.append(
                CategoryScanExecution(
                    scan=scan,
                    prompt=prompt,
                    model=model,
                    temperature=Decimal('0.40'),
                )
            )
        CategoryScanExecution.objects.bulk_create(executions)

        logger.info(
            "Sentinel scan %s created with %d execution records.",
            scan.id, len(executions),
        )

        # --- Step 4: execute prompts via CategoryScanService ---
        try:
            scan_service.execute_scan(scan)
        except Exception as exc:
            logger.exception(
                "Sentinel scan %s execution failed: %s", scan.id, exc,
            )
            scan.mark_failed(f"Sentinel execution failed: {exc}")
            return scan

        if scan.status == 'failed':
            logger.warning(
                "Sentinel scan %s failed during execution.", scan.id,
            )
            return scan

        # --- Step 5: extraction (deterministic only, no LLM) ---
        try:
            scan.mark_status('extracting')
            extractor = CategoryExtractionService()
            extractor.extract_from_scan(scan, use_llm=False)
            logger.info(
                "Sentinel scan %s: extraction complete.", scan.id,
            )
        except Exception as exc:
            logger.exception(
                "Sentinel scan %s extraction failed: %s", scan.id, exc,
            )
            scan.mark_failed(f"Sentinel extraction failed: {exc}")
            return scan

        # --- Step 6: compute metrics ---
        try:
            scan.mark_status('computing_metrics')
            metrics_service = CategoryMetricsService()
            metrics_service.compute_metrics(scan)
            logger.info(
                "Sentinel scan %s: metrics computed.", scan.id,
            )
        except Exception as exc:
            logger.exception(
                "Sentinel scan %s metrics failed: %s", scan.id, exc,
            )
            scan.mark_failed(f"Sentinel metrics failed: {exc}")
            return scan

        # --- Step 7: update discovery stats and mark completed ---
        brands_discovered = (
            CategoryBrandMention.objects.filter(scan=scan)
            .values('brand_name')
            .distinct()
            .count()
        )
        total_mentions = CategoryBrandMention.objects.filter(scan=scan).count()

        scan.brands_discovered = brands_discovered
        scan.total_mentions = total_mentions
        scan.save(update_fields=[
            'brands_discovered', 'total_mentions', 'updated_at',
        ])
        scan.mark_completed()

        # --- Step 8: compare with baseline and store report ---
        try:
            report = self.compare_with_baseline(scan)
            # Store the report in scan metadata for later retrieval
            scan.metadata['sentinel_report'] = {
                'sentinel_scan_id': report.sentinel_scan_id,
                'baseline_scan_id': report.baseline_scan_id,
                'brands_detected': report.brands_detected,
                'brands_in_baseline': report.brands_in_baseline,
                'new_brands': report.new_brands,
                'missing_brands': report.missing_brands,
                'brand_drift': report.brand_drift,
                'top_brand_changed': report.top_brand_changed,
                'baseline_top_brand': report.baseline_top_brand,
                'sentinel_top_brand': report.sentinel_top_brand,
                'max_drift': report.max_drift,
                'trigger_full_scan': report.trigger_full_scan,
                'summary': report.summary,
            }
            scan.save(update_fields=['metadata', 'updated_at'])
            logger.info(
                "Sentinel scan %s complete. Drift detected: %s. "
                "Trigger full scan: %s. Summary: %s",
                scan.id,
                f"{report.max_drift:.1f}%",
                report.trigger_full_scan,
                report.summary,
            )
        except Exception as exc:
            logger.warning(
                "Sentinel scan %s: baseline comparison failed (non-fatal): %s",
                scan.id, exc,
            )

        return scan

    # ================================================================
    # 3. compare_with_baseline
    # ================================================================

    def compare_with_baseline(self, sentinel_scan: CategoryScan) -> SentinelReport:
        """
        Compare a sentinel scan against the most recent full scan.

        The baseline is always the last COMPLETED FULL scan for the same
        category (never another sentinel).

        Args:
            sentinel_scan: A completed sentinel CategoryScan.

        Returns:
            SentinelReport with drift data and trigger flag.
        """
        category = sentinel_scan.category

        # Find the most recent completed FULL scan
        baseline_scan = (
            CategoryScan.objects.filter(
                category=category,
                scan_type='full',
                status='completed',
            )
            .exclude(id=sentinel_scan.id)
            .order_by('-completed_at', '-created_at')
            .first()
        )

        # Load sentinel brand indices
        sentinel_indices = {
            idx.brand_name.strip().lower(): idx
            for idx in CategoryBrandIndex.objects.filter(scan=sentinel_scan)
        }

        # Load baseline brand indices (empty if no baseline)
        baseline_indices = {}
        if baseline_scan:
            baseline_indices = {
                idx.brand_name.strip().lower(): idx
                for idx in CategoryBrandIndex.objects.filter(scan=baseline_scan)
            }

        # Compute drift
        drift_data = self._compute_sentinel_drift(sentinel_indices, baseline_indices)

        # Determine new and missing brands
        sentinel_brand_keys = set(sentinel_indices.keys())
        baseline_brand_keys = set(baseline_indices.keys())

        new_brand_keys = sentinel_brand_keys - baseline_brand_keys
        missing_brand_keys = baseline_brand_keys - sentinel_brand_keys

        # Get canonical names
        new_brands = [
            sentinel_indices[k].brand_name for k in sorted(new_brand_keys)
        ]
        missing_brands = [
            baseline_indices[k].brand_name for k in sorted(missing_brand_keys)
        ]

        # Top brand comparison
        sentinel_top = self._get_top_brand(sentinel_indices)
        baseline_top = self._get_top_brand(baseline_indices)
        top_brand_changed = (
            sentinel_top is not None
            and baseline_top is not None
            and sentinel_top.lower() != baseline_top.lower()
        )

        # Maximum absolute drift
        max_drift = 0.0
        brand_drift_list = drift_data.get('brand_drift', [])
        for bd in brand_drift_list:
            abs_delta = abs(bd.get('delta', 0.0))
            if abs_delta > max_drift:
                max_drift = abs_delta

        # Determine trigger
        trigger = self.should_trigger_full_scan(
            _SentinelReportProxy(
                brand_drift=brand_drift_list,
                top_brand_changed=top_brand_changed,
                new_brands=new_brands,
                baseline_indices=baseline_indices,
            ),
        )

        # Build summary
        summary = self._build_summary_text(
            sentinel_scan=sentinel_scan,
            baseline_scan=baseline_scan,
            brands_detected=len(sentinel_indices),
            brands_in_baseline=len(baseline_indices),
            new_brands=new_brands,
            missing_brands=missing_brands,
            max_drift=max_drift,
            top_brand_changed=top_brand_changed,
            baseline_top=baseline_top,
            sentinel_top=sentinel_top,
            trigger=trigger,
        )

        return SentinelReport(
            sentinel_scan_id=str(sentinel_scan.id),
            baseline_scan_id=str(baseline_scan.id) if baseline_scan else None,
            category_name=category.name,
            timestamp=timezone.now().isoformat(),
            brands_detected=len(sentinel_indices),
            brands_in_baseline=len(baseline_indices),
            new_brands=new_brands,
            missing_brands=missing_brands,
            brand_drift=brand_drift_list,
            top_brand_changed=top_brand_changed,
            baseline_top_brand=baseline_top,
            sentinel_top_brand=sentinel_top,
            max_drift=max_drift,
            trigger_full_scan=trigger,
            summary=summary,
        )

    # ================================================================
    # 4. _compute_sentinel_drift
    # ================================================================

    def _compute_sentinel_drift(
        self,
        sentinel_indices: Dict[str, CategoryBrandIndex],
        baseline_indices: Dict[str, CategoryBrandIndex],
    ) -> dict:
        """
        Compute per-brand drift between sentinel and baseline indices.

        For each brand that appears in the sentinel results:
            - mention_rate delta vs baseline
            - first_mention_share (FMS) delta vs baseline
            - rank change

        Brands present in the sentinel but not in the baseline are
        reported with baseline values of 0.

        Args:
            sentinel_indices: Dict {lowercase_name: CategoryBrandIndex}
                              from the sentinel scan.
            baseline_indices: Dict {lowercase_name: CategoryBrandIndex}
                              from the last full scan.

        Returns:
            Dict with key 'brand_drift': list of per-brand drift dicts.
            Each dict contains:
                brand, baseline_mr, sentinel_mr, delta,
                baseline_fms, sentinel_fms, fms_delta,
                baseline_rank, sentinel_rank
        """
        brand_drift: List[dict] = []

        for brand_key, sentinel_idx in sentinel_indices.items():
            baseline_idx = baseline_indices.get(brand_key)

            baseline_mr = float(baseline_idx.mention_rate) if baseline_idx else 0.0
            sentinel_mr = float(sentinel_idx.mention_rate)
            delta = sentinel_mr - baseline_mr

            baseline_fms = float(baseline_idx.first_mention_share) if baseline_idx else 0.0
            sentinel_fms = float(sentinel_idx.first_mention_share)
            fms_delta = sentinel_fms - baseline_fms

            baseline_rank = baseline_idx.rank if baseline_idx else 0
            sentinel_rank = sentinel_idx.rank

            brand_drift.append({
                'brand': sentinel_idx.brand_name,
                'baseline_mr': round(baseline_mr, 2),
                'sentinel_mr': round(sentinel_mr, 2),
                'delta': round(delta, 2),
                'baseline_fms': round(baseline_fms, 2),
                'sentinel_fms': round(sentinel_fms, 2),
                'fms_delta': round(fms_delta, 2),
                'baseline_rank': baseline_rank,
                'sentinel_rank': sentinel_rank,
            })

        # Sort by absolute delta descending (biggest movers first)
        brand_drift.sort(key=lambda d: abs(d['delta']), reverse=True)

        return {'brand_drift': brand_drift}

    # ================================================================
    # 5. should_trigger_full_scan
    # ================================================================

    def should_trigger_full_scan(
        self,
        sentinel_report,
        threshold: float = 15.0,
    ) -> bool:
        """
        Determine whether a full re-scan is warranted based on sentinel drift.

        Returns True if ANY of:
            - Any brand's mention_rate changed by more than ``threshold``%
              (absolute)
            - A top-5 brand (by baseline rank) dropped >3 ranks
            - A new brand appeared that was not in the baseline at all
              with >10% mention rate
            - The category's top brand changed

        Args:
            sentinel_report: SentinelReport instance (or proxy with the
                             required attributes).
            threshold:       Mention-rate drift threshold in absolute
                             percentage points (default 15.0).

        Returns:
            True if a full scan should be triggered.
        """
        # --- Check 1: large mention-rate drift ---
        for bd in sentinel_report.brand_drift:
            if abs(bd.get('delta', 0.0)) > threshold:
                logger.info(
                    "Trigger: brand '%s' mention_rate drifted by %.1f%% "
                    "(threshold: %.1f%%)",
                    bd.get('brand', '?'), bd.get('delta', 0), threshold,
                )
                return True

        # --- Check 2: top-5 brand rank drop >3 ---
        for bd in sentinel_report.brand_drift:
            baseline_rank = bd.get('baseline_rank', 0)
            sentinel_rank = bd.get('sentinel_rank', 0)
            if 1 <= baseline_rank <= 5 and sentinel_rank > 0:
                rank_drop = sentinel_rank - baseline_rank
                if rank_drop > 3:
                    logger.info(
                        "Trigger: top-5 brand '%s' dropped from rank %d to %d "
                        "(drop=%d > 3)",
                        bd.get('brand', '?'), baseline_rank,
                        sentinel_rank, rank_drop,
                    )
                    return True

        # --- Check 3: new brand with >10% mention rate ---
        new_brands_set = set(
            b.lower() for b in getattr(sentinel_report, 'new_brands', [])
        )
        if new_brands_set:
            for bd in sentinel_report.brand_drift:
                brand_lower = bd.get('brand', '').lower()
                if brand_lower in new_brands_set:
                    if bd.get('sentinel_mr', 0) > 10.0:
                        logger.info(
                            "Trigger: new brand '%s' appeared with %.1f%% "
                            "mention rate (>10%%)",
                            bd.get('brand', '?'), bd.get('sentinel_mr', 0),
                        )
                        return True

        # --- Check 4: top brand changed ---
        if getattr(sentinel_report, 'top_brand_changed', False):
            logger.info(
                "Trigger: top brand changed from '%s' to '%s'",
                getattr(sentinel_report, 'baseline_top_brand', '?'),
                getattr(sentinel_report, 'sentinel_top_brand', '?'),
            )
            return True

        return False

    # ================================================================
    # 6. get_sentinel_history
    # ================================================================

    def get_sentinel_history(
        self,
        category: CategoryProfile,
        limit: int = 20,
    ) -> List[dict]:
        """
        Return recent sentinel scan results with drift flags.

        Each entry includes:
            scan_id, date, brands_detected, drift_detected,
            top_brand, trigger_full_scan

        Args:
            category: The CategoryProfile to query.
            limit:    Maximum number of results (default 20).

        Returns:
            List of dicts, most recent first.
        """
        sentinel_scans = (
            CategoryScan.objects.filter(
                category=category,
                scan_type='sentinel',
                status='completed',
            )
            .order_by('-completed_at', '-created_at')[:limit]
        )

        history: List[dict] = []
        for scan in sentinel_scans:
            report_data = (scan.metadata or {}).get('sentinel_report', {})

            # Get top brand from stored report or from brand index
            top_brand = report_data.get('sentinel_top_brand')
            if not top_brand:
                top_idx = (
                    CategoryBrandIndex.objects
                    .filter(scan=scan)
                    .order_by('rank')
                    .first()
                )
                top_brand = top_idx.brand_name if top_idx else None

            history.append({
                'scan_id': str(scan.id),
                'date': (
                    scan.completed_at.isoformat()
                    if scan.completed_at
                    else scan.created_at.isoformat()
                ),
                'brands_detected': scan.brands_discovered,
                'drift_detected': report_data.get('max_drift', 0.0) > 0,
                'max_drift': report_data.get('max_drift', 0.0),
                'top_brand': top_brand,
                'trigger_full_scan': report_data.get('trigger_full_scan', False),
                'new_brands': report_data.get('new_brands', []),
                'missing_brands': report_data.get('missing_brands', []),
                'top_brand_changed': report_data.get('top_brand_changed', False),
                'summary': report_data.get('summary', ''),
            })

        return history

    # ================================================================
    # Internal helpers
    # ================================================================

    @staticmethod
    def _get_top_brand(
        indices: Dict[str, CategoryBrandIndex],
    ) -> Optional[str]:
        """
        Get the top-ranked brand name from a dict of brand indices.

        Returns None if the dict is empty.
        """
        if not indices:
            return None
        top = min(indices.values(), key=lambda idx: idx.rank)
        return top.brand_name

    @staticmethod
    def _build_summary_text(
        sentinel_scan: CategoryScan,
        baseline_scan: Optional[CategoryScan],
        brands_detected: int,
        brands_in_baseline: int,
        new_brands: List[str],
        missing_brands: List[str],
        max_drift: float,
        top_brand_changed: bool,
        baseline_top: Optional[str],
        sentinel_top: Optional[str],
        trigger: bool,
    ) -> str:
        """Build a human-readable summary string for the SentinelReport."""
        parts: List[str] = []

        parts.append(
            f"Sentinel scan detected {brands_detected} brands "
            f"(baseline: {brands_in_baseline})."
        )

        if not baseline_scan:
            parts.append("No baseline full scan found for comparison.")
            return " ".join(parts)

        if new_brands:
            parts.append(
                f"New brands: {', '.join(new_brands[:5])}"
                + (f" (+{len(new_brands) - 5} more)" if len(new_brands) > 5 else "")
                + "."
            )

        if missing_brands:
            parts.append(
                f"Missing from sentinel: {', '.join(missing_brands[:5])}"
                + (f" (+{len(missing_brands) - 5} more)" if len(missing_brands) > 5 else "")
                + "."
            )

        parts.append(f"Max mention-rate drift: {max_drift:.1f}%.")

        if top_brand_changed:
            parts.append(
                f"Top brand changed: {baseline_top} -> {sentinel_top}."
            )

        if trigger:
            parts.append("RECOMMENDATION: Full re-scan needed.")
        else:
            parts.append("Category appears stable -- no full scan needed.")

        return " ".join(parts)


# ---------------------------------------------------------------------------
# Internal proxy used by should_trigger_full_scan when called from
# compare_with_baseline (before the SentinelReport is fully constructed).
# ---------------------------------------------------------------------------

class _SentinelReportProxy:
    """
    Lightweight proxy that provides the attributes should_trigger_full_scan
    needs, without requiring a fully constructed SentinelReport.
    """

    def __init__(
        self,
        brand_drift: List[dict],
        top_brand_changed: bool,
        new_brands: List[str],
        baseline_indices: Dict[str, CategoryBrandIndex],
    ):
        self.brand_drift = brand_drift
        self.top_brand_changed = top_brand_changed
        self.new_brands = new_brands
        # We don't need the full report attributes for the trigger check
        self.baseline_top_brand = None
        self.sentinel_top_brand = None
