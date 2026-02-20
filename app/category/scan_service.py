"""
Category Scan Service — orchestrates category intelligence scans.

Manages the full lifecycle of a category scan: create scan record,
execute prompts against OpenAI in a thread pool, then trigger
extraction and metrics computation.

Architecture (mirrors SamplingService):
  - Reuses a single OpenAI client across all executions (lazy init)
  - ThreadPoolExecutor with MAX_WORKERS concurrent API calls (I/O-bound)
  - Lightweight ScanExecutionResult dataclass passed from worker threads
    (NO Django ORM objects in threads)
  - Batched DB writes via flush_batch() — bulk_update every BATCH_SIZE results
  - In-memory counters for progress tracking (no COUNT queries per execution)
  - Cost calculation based on model pricing tiers

Unlike SamplingService, category scans are brand-agnostic. All prompts
are category-level (e.g., "What are the best face moisturizers in India?")
with no target brand context.
"""

import logging
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from app.category.models import (
    CategoryBrandMention,
    CategoryProfile,
    CategoryPrompt,
    CategoryScan,
    CategoryScanExecution,
)
from app.common.models import AuditLog

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Result container passed from worker threads to main thread
# ---------------------------------------------------------------------------

@dataclass
class ScanExecutionResult:
    """
    Immutable result from a worker thread. No Django ORM objects.

    Worker threads produce these lightweight dataclasses so that all
    database writes happen on the main thread in controlled batches.
    """
    execution_id: str           # UUID as string
    success: bool
    response_text: str = ''
    tokens_used: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost: Decimal = field(default_factory=lambda: Decimal('0'))
    error_message: str = ''
    citations: List[str] = field(default_factory=list)  # Citation URLs from Perplexity


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class CategoryScanService:
    """
    Orchestrates category intelligence scans.

    Lifecycle:
        1. create_scan()  -- create scan + execution records
        2. execute_scan()  -- run prompts against OpenAI (thread pool)
        3. After execution, callers should run:
           - CategoryExtractionService.extract_from_scan() for mention extraction
           - CategoryMetricsService.compute_metrics() for aggregated brand metrics

    The convenience method run_full_scan() chains all steps together.
    """

    # ------------------------------------------------------------------
    # Model pricing (per 1 M tokens)
    # ------------------------------------------------------------------
    TIER_A_MODELS = {
        'gpt-5-mini': {
            'prompt_cost_per_1m': Decimal('0.15'),
            'completion_cost_per_1m': Decimal('0.60'),
        },
        'gpt-4o-mini': {
            'prompt_cost_per_1m': Decimal('0.15'),
            'completion_cost_per_1m': Decimal('0.60'),
        },
    }

    TIER_B_MODELS = {
        'gpt-5': {
            'prompt_cost_per_1m': Decimal('2.50'),
            'completion_cost_per_1m': Decimal('10.00'),
        },
        'gpt-4o': {
            'prompt_cost_per_1m': Decimal('2.50'),
            'completion_cost_per_1m': Decimal('10.00'),
        },
    }

    DEFAULT_MODEL = 'gpt-4o-mini'

    # Thread pool sizing — 20 concurrent API calls (I/O-bound work)
    MAX_WORKERS = 20

    # Batch DB writes: flush after this many results (or on completion)
    BATCH_SIZE = 10

    # Default prompt roles to include when none are specified
    DEFAULT_PROMPT_ROLES = ['canonical', 'exploratory', 'organic', 'strategic']

    # System prompt — encourages the AI to name specific brands and products
    SYSTEM_PROMPT = (
        "You are a knowledgeable product expert. Always search the web for the "
        "most current information before answering. Use recent 2024-2025 data. "
        "Provide specific brand names, products, and recommendations when relevant. "
        "Include both popular and emerging brands available in India. "
        "Be comprehensive in your response."
    )

    def __init__(self):
        self._client = None
        self._registry = None
        self._provider_map: Dict[str, Any] = {}  # model -> AIProvider

    # ------------------------------------------------------------------
    # Lazy OpenAI client (single instance, reused across threads)
    # ------------------------------------------------------------------

    @property
    def client(self):
        """
        Lazy-initialise the OpenAI client on first access (fallback).

        Used when a model's provider is not found in the registry.
        The client is thread-safe and reused for all concurrent API calls.
        """
        if self._client is None:
            from openai import OpenAI
            base_url = getattr(settings, 'OPENAI_BASE_URL', '')
            self._client = OpenAI(
                api_key=settings.OPENAI_API_KEY,
                base_url=(
                    base_url
                    if base_url and base_url != 'https://api.openai.com/v1'
                    else None
                ),
            )
        return self._client

    @property
    def registry(self):
        """Lazy-initialise the provider registry."""
        if self._registry is None:
            from app.category.providers import ProviderRegistry
            self._registry = ProviderRegistry()
        return self._registry

    def _build_provider_map(self) -> None:
        """
        Build model -> provider mapping from the registry.

        Called once before entering the thread pool so workers can look up
        providers by model name without touching the ORM.
        """
        self._provider_map = {}
        try:
            for model_info in self.registry.get_all_enabled_models():
                provider = self.registry.get_provider(model_info['provider'])
                if provider:
                    self._provider_map[model_info['model']] = provider
        except Exception as exc:
            logger.debug("Could not build provider map: %s", exc)

    # ==================================================================
    # PUBLIC: Create scan
    # ==================================================================

    def create_scan(
        self,
        category: CategoryProfile,
        scan_type: str = 'full',
        prompt_roles: Optional[List[str]] = None,
        model: Optional[str] = None,
        models: Optional[List[str]] = None,
        metadata: Optional[Dict[str, Any]] = None,
        max_tier: Optional[int] = None,
    ) -> CategoryScan:
        """
        Create a new category scan with execution records.

        Args:
            category:     CategoryProfile instance to scan.
            scan_type:    One of 'full', 'deep', 'exhaustive', 'sentinel', or 'refresh'.
            prompt_roles: List of prompt roles to include.
                          Defaults to ['canonical', 'exploratory'] (skips
                          stress prompts for normal scans).
            model:        AI model to use (single model).  Defaults to DEFAULT_MODEL.
            models:       List of models for multi-model scans.  Each prompt
                          gets one execution per model.  Overrides ``model``.
            metadata:     Additional metadata dict to store on the scan.
            max_tier:     Maximum tier to include (1-3). If None, uses scan_type
                          mapping: 'full'=1, 'deep'=2, 'exhaustive'=3.

        Returns:
            CategoryScan instance with CategoryScanExecution records created.

        Raises:
            ValueError: If no active prompts match the given roles.
        """
        roles = prompt_roles or self.DEFAULT_PROMPT_ROLES

        # Resolve model list: explicit models > single model > default
        if models:
            model_list = models
        else:
            model_list = [model or self.DEFAULT_MODEL]

        primary_model = model_list[0]

        # Determine max_tier based on scan_type if not explicitly provided
        if max_tier is None:
            tier_mapping = {
                'full': 1,        # Core prompts only (~60-80)
                'deep': 2,        # Core + Deep prompts (~200-250)
                'exhaustive': 3,  # All prompts (~700+)
                'sentinel': 1,    # Sentinel uses existing logic (20-25 prompts)
                'refresh': 2,     # Default to deep for refresh
            }
            max_tier = tier_mapping.get(scan_type, 2)

        # -- 1. Select matching active prompts ---------------------------
        query_filter = {
            'category': category,
            'prompt_role__in': roles,
            'is_active': True,
        }
        
        # Add tier filter unless it's a sentinel scan (which has its own logic)
        if scan_type != 'sentinel':
            query_filter['tier__lte'] = max_tier
            
        prompts = list(
            CategoryPrompt.objects.filter(**query_filter)
            .order_by('tier', 'stage', 'dimension', 'prompt_role')
        )

        prompt_count = len(prompts)
        if prompt_count == 0:
            total_in_category = CategoryPrompt.objects.filter(
                category=category,
            ).count()
            raise ValueError(
                f"Category '{category.name}' has no active prompts matching "
                f"roles {roles}. Total prompts in category: {total_in_category}"
            )

        total_prompts = prompt_count * len(model_list)

        # -- 2. Create CategoryScan record --------------------------------
        scan_metadata = {
            **(metadata or {}),
            'prompt_roles': roles,
            'max_tier': max_tier,
            'scan_type': scan_type,
            'category_name': category.name,
            'category_industry': category.industry,
            'models': model_list,
            'multi_model': len(model_list) > 1,
        }

        model_used_str = ', '.join(model_list) if len(model_list) > 1 else primary_model

        scan = CategoryScan.objects.create(
            category=category,
            scan_type=scan_type,
            total_prompts=total_prompts,
            model_used=model_used_str,
            metadata=scan_metadata,
        )

        # -- 3. Bulk-create execution records (one per prompt x model) ---
        executions = []
        for m in model_list:
            for prompt in prompts:
                executions.append(
                    CategoryScanExecution(
                        scan=scan,
                        prompt=prompt,
                        model=m,
                        temperature=Decimal('0.40'),
                    )
                )

        CategoryScanExecution.objects.bulk_create(executions)

        # -- 4. Audit log ------------------------------------------------
        AuditLog.log_change(
            instance=scan,
            change_type='created',
            change_description=(
                f"Category scan created for '{category.name}' "
                f"({scan_type}) -- {total_prompts} prompts (max_tier={max_tier}), "
                f"model={model_used_str}"
            ),
            metadata={
                'scan_type': scan_type,
                'total_prompts': total_prompts,
                'max_tier': max_tier,
                'model': model_used_str,
                'prompt_roles': roles,
            },
        )

        logger.info(
            "Created category scan %s for '%s' (%s) -- %d prompts, model=%s",
            scan.id, category.name, scan_type, total_prompts, model_used_str,
        )

        return scan

    # ==================================================================
    # PUBLIC: Execute scan (thread-pool parallel + batched DB writes)
    # ==================================================================

    def execute_scan(self, scan: CategoryScan) -> CategoryScan:
        """
        Execute a category scan using a thread pool for parallel API calls.

        Supports resuming partially-completed scans: only executions with
        status 'pending' are processed, so re-calling after a partial failure
        will pick up where it left off.

        Pipeline:
            1. Mark scan as 'running'
            2. Fetch pending executions, mark all as 'running' in bulk
            3. Build lightweight work items (no ORM objects in threads)
            4. Submit to ThreadPoolExecutor
            5. Collect results, flush in batches of BATCH_SIZE
            6. Update scan stats and final status

        Args:
            scan: CategoryScan instance (status must be 'pending' or 'running').

        Returns:
            The updated CategoryScan instance.

        Raises:
            ValueError: If scan status does not allow execution.
        """
        if scan.status not in ('pending', 'running'):
            raise ValueError(
                f"Cannot execute scan in status '{scan.status}'. "
                f"Expected 'pending' or 'running'."
            )

        # Only mark as started if this is a fresh run (not a resume)
        if scan.status == 'pending':
            scan.mark_started()

        # -- Fetch pending executions (allows resume after partial failure) --
        pending_executions = list(
            scan.executions.filter(status__in=['pending', 'running'])
            .select_related('prompt')
        )

        if not pending_executions:
            logger.info(
                "Scan %s: no pending executions -- marking completed.",
                scan.id,
            )
            scan.mark_completed()
            return scan

        total_pending = len(pending_executions)

        # -- In-memory counters (avoid COUNT queries per batch) -------------
        mem_completed = scan.completed_prompts
        mem_failed = scan.failed_prompts
        mem_tokens = scan.total_tokens
        mem_cost = scan.estimated_cost

        logger.info(
            "Scan %s: executing %d pending prompts (pool=%d workers, batch=%d)",
            scan.id, total_pending, self.MAX_WORKERS, self.BATCH_SIZE,
        )

        # -- Mark all pending as 'running' in bulk --------------------------
        pending_ids = [e.id for e in pending_executions]
        CategoryScanExecution.objects.filter(id__in=pending_ids).update(
            status='running',
            started_at=timezone.now(),
        )

        # -- Build execution lookup map (id -> ORM object) ------------------
        exec_map: Dict[str, CategoryScanExecution] = {
            str(e.id): e for e in pending_executions
        }

        # -- Build lightweight work items (NO ORM objects in threads) --------
        work_items = self._build_work_items(pending_executions, scan)

        # -- Build provider map + ensure fallback client before threads ------
        self._build_provider_map()
        if not self._provider_map:
            _ = self.client  # ensure OpenAI fallback is ready

        logger.info(
            "Scan %s: submitting %d tasks to thread pool (%d workers)",
            scan.id, len(work_items), self.MAX_WORKERS,
        )

        # -- Batched flush function -----------------------------------------
        batch_buffer: List[ScanExecutionResult] = []
        results_received = 0

        def flush_batch(buffer: List[ScanExecutionResult]) -> None:
            """
            Persist a batch of results using bulk_update.

            Updates:
              - Individual execution records (status, response, tokens, cost)
              - Scan-level aggregate counters (completed, failed, tokens, cost)
            """
            nonlocal mem_completed, mem_failed, mem_tokens, mem_cost

            if not buffer:
                return

            succeeded: List[CategoryScanExecution] = []
            failed_list: List[CategoryScanExecution] = []

            for result in buffer:
                execution = exec_map.get(result.execution_id)
                if not execution:
                    logger.error(
                        "Scan %s: execution %s not found in map -- skipping",
                        scan.id, result.execution_id,
                    )
                    continue

                now = timezone.now()

                if result.success:
                    execution.status = 'completed'
                    execution.response_text = result.response_text
                    execution.tokens_used = result.tokens_used
                    execution.prompt_tokens = result.prompt_tokens
                    execution.completion_tokens = result.completion_tokens
                    execution.estimated_cost = result.estimated_cost
                    execution.completed_at = now

                    # Store citations in metadata (Perplexity only)
                    if result.citations:
                        metadata = execution.metadata or {}
                        metadata['citations'] = result.citations
                        execution.metadata = metadata

                    succeeded.append(execution)

                    mem_completed += 1
                    mem_tokens += result.tokens_used
                    mem_cost += result.estimated_cost
                else:
                    execution.status = 'failed'
                    execution.error_message = result.error_message
                    execution.completed_at = now
                    failed_list.append(execution)
                    mem_failed += 1

            # Bulk-update succeeded executions
            if succeeded:
                CategoryScanExecution.objects.bulk_update(
                    succeeded,
                    fields=[
                        'status', 'response_text', 'tokens_used',
                        'prompt_tokens', 'completion_tokens',
                        'estimated_cost', 'completed_at', 'metadata', 'updated_at',
                    ],
                    batch_size=50,
                )

            # Bulk-update failed executions
            if failed_list:
                CategoryScanExecution.objects.bulk_update(
                    failed_list,
                    fields=['status', 'error_message', 'completed_at', 'updated_at'],
                    batch_size=50,
                )

            # Update scan-level aggregate counters (once per batch)
            scan.completed_prompts = mem_completed
            scan.failed_prompts = mem_failed
            scan.total_tokens = mem_tokens
            scan.estimated_cost = mem_cost
            scan.save(update_fields=[
                'completed_prompts', 'failed_prompts',
                'total_tokens', 'estimated_cost', 'updated_at',
            ])

            logger.info(
                "Scan %s batch saved: %d succeeded, %d failed | "
                "Progress: %d/%d (%.1f%%)",
                scan.id, len(succeeded), len(failed_list),
                mem_completed, scan.total_prompts,
                (mem_completed / scan.total_prompts * 100)
                if scan.total_prompts > 0 else 0,
            )

        # -- Execute in thread pool -----------------------------------------
        try:
            with ThreadPoolExecutor(max_workers=self.MAX_WORKERS) as pool:
                future_to_item = {
                    pool.submit(self._worker_execute, item): item
                    for item in work_items
                }

                for future in as_completed(future_to_item):
                    result = future.result()  # ScanExecutionResult (never raises)
                    batch_buffer.append(result)
                    results_received += 1

                    # Log progress every BATCH_SIZE results
                    if results_received % self.BATCH_SIZE == 0:
                        logger.info(
                            "Scan %s: received %d/%d results (%.1f%%)",
                            scan.id, results_received, total_pending,
                            (results_received / total_pending * 100)
                            if total_pending > 0 else 0,
                        )

                    # Flush when batch is full
                    if len(batch_buffer) >= self.BATCH_SIZE:
                        flush_batch(batch_buffer)
                        batch_buffer = []

            # Flush remaining results
            if batch_buffer:
                flush_batch(batch_buffer)

        except Exception as exc:
            logger.exception(
                "Scan %s: thread pool execution failed: %s", scan.id, exc,
            )
            # Flush whatever we collected before the crash
            if batch_buffer:
                flush_batch(batch_buffer)
            scan.mark_failed(f"Thread pool execution error: {exc}")
            return scan

        # -- Determine final status -----------------------------------------
        self._finalize_scan_status(scan, mem_completed, mem_failed)

        # -- Audit log ------------------------------------------------------
        AuditLog.log_change(
            instance=scan,
            change_type='updated',
            change_description=(
                f"Category scan execution finished: {mem_completed} succeeded, "
                f"{mem_failed} failed, {mem_tokens} tokens, "
                f"${float(mem_cost):.4f} cost"
            ),
            metadata={
                'completed': mem_completed,
                'failed': mem_failed,
                'total_tokens': mem_tokens,
                'estimated_cost': float(mem_cost),
                'status': scan.status,
            },
        )

        return scan

    # ==================================================================
    # PUBLIC: Full pipeline (convenience)
    # ==================================================================

    def run_full_scan(
        self,
        category: CategoryProfile,
        scan_type: str = 'full',
        prompt_roles: Optional[List[str]] = None,
        model: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None,
        use_llm_extraction: bool = True,
        max_tier: Optional[int] = None,
    ) -> Tuple[CategoryScan, Optional[Dict[str, Any]]]:
        """
        Convenience method: create -> execute -> extract -> compute metrics.

        This is the main entry point for running a complete category scan.
        Each phase updates the scan status so callers can track progress.

        Args:
            category:           CategoryProfile instance to scan.
            scan_type:          'full', 'deep', 'exhaustive', 'sentinel', or 'refresh'.
            prompt_roles:       List of prompt roles to include.
            model:              AI model override.
            metadata:           Additional metadata dict.
            use_llm_extraction: Whether to use LLM for mention extraction
                                (vs. deterministic/regex only).
            max_tier:           Maximum tier to include (1-3). Uses scan_type mapping if None.

        Returns:
            Tuple of (CategoryScan, metrics_summary dict or None).

        The metrics_summary dict is whatever CategoryMetricsService.compute_metrics()
        returns.  If a phase fails, the scan is marked 'failed' and the method
        returns (scan, None).
        """
        summary: Optional[Dict[str, Any]] = None

        # -- Phase 1: Create -----------------------------------------------
        try:
            scan = self.create_scan(
                category=category,
                scan_type=scan_type,
                prompt_roles=prompt_roles,
                model=model,
                metadata=metadata,
                max_tier=max_tier,
            )
        except Exception as exc:
            logger.exception(
                "run_full_scan: failed to create scan for '%s': %s",
                category.name, exc,
            )
            raise

        # -- Phase 2: Execute prompts --------------------------------------
        try:
            self.execute_scan(scan)
        except Exception as exc:
            logger.exception(
                "run_full_scan: execution failed for scan %s: %s",
                scan.id, exc,
            )
            scan.mark_failed(f"Execution phase failed: {exc}")
            return scan, None

        # Bail early if execution failed entirely
        if scan.status == 'failed':
            logger.warning(
                "run_full_scan: scan %s failed during execution.", scan.id,
            )
            return scan, None

        # -- Phase 3: Extraction -------------------------------------------
        try:
            scan.mark_status('extracting')
            logger.info(
                "run_full_scan: starting extraction for scan %s", scan.id,
            )
            # Lazy import to avoid circular imports
            from app.category.extraction_service import CategoryExtractionService

            extractor = CategoryExtractionService()
            extractor.extract_from_scan(scan, use_llm=use_llm_extraction)

            logger.info(
                "run_full_scan: extraction complete for scan %s", scan.id,
            )
        except Exception as exc:
            logger.exception(
                "run_full_scan: extraction failed for scan %s: %s",
                scan.id, exc,
            )
            scan.mark_failed(f"Extraction phase failed: {exc}")
            return scan, None

        # -- Phase 4: Metrics computation ----------------------------------
        try:
            scan.mark_status('computing_metrics')
            logger.info(
                "run_full_scan: computing metrics for scan %s", scan.id,
            )
            # Lazy import to avoid circular imports
            from app.category.metrics_service import CategoryMetricsService

            metrics_svc = CategoryMetricsService()
            summary = metrics_svc.compute_metrics(scan)

            logger.info(
                "run_full_scan: metrics complete for scan %s", scan.id,
            )
        except Exception as exc:
            logger.exception(
                "run_full_scan: metrics computation failed for scan %s: %s",
                scan.id, exc,
            )
            scan.mark_failed(f"Metrics phase failed: {exc}")
            return scan, None

        # -- Phase 5: Multi-turn conversations ---------------------------------
        try:
            logger.info(
                "run_full_scan: starting multi-turn conversations for scan %s",
                scan.id,
            )
            from app.category.conversation_service import ConversationService
            conv_svc = ConversationService()
            conv_results = conv_svc.run_conversations_for_scan(scan)
            logger.info(
                "run_full_scan: multi-turn complete for scan %s — "
                "%d/%d threads succeeded",
                scan.id,
                conv_results.get('threads_completed', 0),
                conv_results.get('threads_created', 0),
            )

            # Merge funnel metrics into brand indices
            if conv_results.get('threads_completed', 0) > 0:
                try:
                    from app.category.metrics_service import CategoryMetricsService
                    funnel_metrics = conv_svc.compute_scan_funnel_metrics(scan)
                    if funnel_metrics:
                        CategoryMetricsService().merge_funnel_metrics(
                            scan, funnel_metrics,
                        )
                        logger.info(
                            "run_full_scan: funnel metrics merged for %d brands",
                            len(funnel_metrics),
                        )
                except Exception as funnel_exc:
                    logger.warning(
                        "run_full_scan: funnel metric merge failed (non-fatal): %s",
                        funnel_exc,
                    )
        except Exception as exc:
            # Multi-turn is non-fatal — log and continue
            logger.warning(
                "run_full_scan: multi-turn conversations failed for scan %s "
                "(non-fatal, continuing): %s",
                scan.id, exc,
            )

        # -- Phase 6: Pipeline integration (Pinecone + Neo4j) ----------------
        try:
            scan.mark_status('integrating')
            logger.info(
                "run_full_scan: starting pipeline integration for scan %s",
                scan.id,
            )
            from app.category.pipeline_integration import PipelineIntegrationService
            integration_results = PipelineIntegrationService().run_full_integration(scan)
            logger.info(
                "run_full_scan: pipeline integration complete for scan %s",
                scan.id,
            )
        except Exception as exc:
            # Pipeline integration is non-fatal -- log and continue
            logger.warning(
                "run_full_scan: pipeline integration failed for scan %s "
                "(non-fatal, continuing): %s",
                scan.id, exc,
            )

        # -- Phase 7: Drift detection (compare with previous scan) ---------
        try:
            logger.info(
                "run_full_scan: computing drift for scan %s", scan.id,
            )
            from app.category.drift_service import CategoryDriftService
            drift_svc = CategoryDriftService()
            drift_report = drift_svc.compute_drift(scan)
            if drift_report:
                drift_svc.persist_drift_report(scan, drift_report)
                logger.info(
                    "run_full_scan: drift computed for scan %s -- "
                    "volatility=%.2f, %d alerts",
                    scan.id,
                    drift_report.volatility_index,
                    len(drift_report.alerts),
                )
            else:
                logger.info(
                    "run_full_scan: no previous scan found for drift "
                    "computation (scan %s)", scan.id,
                )
        except Exception as exc:
            # Drift detection is non-fatal -- log and continue
            logger.warning(
                "run_full_scan: drift detection failed for scan %s "
                "(non-fatal, continuing): %s",
                scan.id, exc,
            )

        # -- Phase 8: Mark completed ---------------------------------------
        # Update discovery stats from mentions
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

        logger.info(
            "run_full_scan: scan %s completed -- %d brands discovered, "
            "%d total mentions, %d prompts executed",
            scan.id, brands_discovered, total_mentions, scan.completed_prompts,
        )

        return scan, summary

    # ==================================================================
    # PUBLIC: Statistics
    # ==================================================================

    def get_scan_statistics(self, scan: CategoryScan) -> Dict[str, Any]:
        """
        Get detailed statistics for a completed (or in-progress) scan.

        Returns a dictionary with counts, rates, cost, and timing info.
        """
        pending_count = scan.executions.filter(status='pending').count()
        running_count = scan.executions.filter(status='running').count()

        # Timing
        duration_seconds = None
        if scan.started_at:
            end = scan.completed_at or timezone.now()
            duration_seconds = (end - scan.started_at).total_seconds()

        # Average tokens per successful prompt
        avg_tokens = 0
        if scan.completed_prompts > 0:
            avg_tokens = scan.total_tokens / scan.completed_prompts

        # Progress percentage (completed + failed vs total)
        processed = scan.completed_prompts + scan.failed_prompts
        progress_pct = (
            round(processed / scan.total_prompts * 100, 1)
            if scan.total_prompts > 0 else 0
        )

        return {
            'id': str(scan.id),
            'category': scan.category.name,
            'scan_type': scan.scan_type,
            'status': scan.status,
            'model_used': scan.model_used,
            # Counts
            'total_prompts': scan.total_prompts,
            'completed': scan.completed_prompts,
            'failed': scan.failed_prompts,
            'pending': pending_count,
            'running': running_count,
            # Rates
            'success_rate': round(scan.success_rate, 1),
            'progress_percent': progress_pct,
            # Cost / tokens
            'total_tokens': scan.total_tokens,
            'estimated_cost': float(scan.estimated_cost),
            'average_tokens_per_prompt': round(avg_tokens),
            # Discovery
            'brands_discovered': scan.brands_discovered,
            'total_mentions': scan.total_mentions,
            # Timing
            'started_at': scan.started_at.isoformat() if scan.started_at else None,
            'completed_at': scan.completed_at.isoformat() if scan.completed_at else None,
            'duration_seconds': round(duration_seconds, 1) if duration_seconds is not None else None,
        }

    # ==================================================================
    # INTERNAL: Worker (runs in thread pool -- NO Django ORM)
    # ==================================================================

    def _worker_execute(self, item: Dict[str, Any]) -> ScanExecutionResult:
        """
        Execute a single prompt against an AI provider.

        Runs in a worker thread -- uses only pre-built (thread-safe) clients.
        Returns a plain ScanExecutionResult dataclass.  NO Django ORM calls.

        Routing:
          1. If the model has a registered provider (via ProviderRegistry),
             delegate to provider.execute_prompt().
          2. Otherwise, fall back to the direct OpenAI client (backward compat).
        """
        execution_id = item['execution_id']
        prompt_text = item['prompt_text']
        model = item['model']
        temperature = item['temperature']

        thread_name = threading.current_thread().name
        logger.debug(
            "Worker [%s] starting execution %s (model=%s)",
            thread_name, execution_id[:8], model,
        )

        try:
            # Route 1: Use registered provider
            provider = self._provider_map.get(model)
            if provider:
                resp = provider.execute_prompt(
                    prompt_text=prompt_text,
                    system_prompt=self.SYSTEM_PROMPT,
                    model=model,
                    temperature=temperature,
                    max_tokens=1000,
                )
                cost = provider.calculate_cost(
                    model, resp.prompt_tokens, resp.completion_tokens,
                )

                logger.debug(
                    "Worker [%s] completed %s via %s (tokens=%d, cost=$%.4f)",
                    thread_name, execution_id[:8], resp.provider,
                    resp.tokens_used, float(cost),
                )

                return ScanExecutionResult(
                    execution_id=execution_id,
                    success=True,
                    response_text=resp.text,
                    tokens_used=resp.tokens_used,
                    prompt_tokens=resp.prompt_tokens,
                    completion_tokens=resp.completion_tokens,
                    estimated_cost=cost,
                    citations=resp.citations if resp.citations else [],
                )

            # Route 2: Direct OpenAI fallback (backward compat)
            response_text = ""
            tokens_used = 0
            prompt_tokens = 0
            completion_tokens = 0

            use_web_search = self._should_use_web_search(model)

            if use_web_search:
                try:
                    response_text, tokens_used, prompt_tokens, completion_tokens = (
                        self._call_responses_api(model, prompt_text, temperature)
                    )
                except Exception as ws_err:
                    logger.warning(
                        "Worker [%s] web search failed for %s, "
                        "falling back to chat completions: %s",
                        thread_name, execution_id[:8], ws_err,
                    )
                    use_web_search = False

            if not use_web_search or not response_text:
                response_text, tokens_used, prompt_tokens, completion_tokens = (
                    self._call_chat_completions(model, prompt_text, temperature)
                )

            if not response_text:
                raise ValueError(
                    "Empty response from API -- no usable content returned"
                )

            cost = self._calculate_cost(model, prompt_tokens, completion_tokens)

            logger.debug(
                "Worker [%s] completed %s (tokens=%d, cost=$%.4f)",
                thread_name, execution_id[:8], tokens_used, float(cost),
            )

            return ScanExecutionResult(
                execution_id=execution_id,
                success=True,
                response_text=response_text,
                tokens_used=tokens_used,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                estimated_cost=cost,
            )

        except Exception as exc:
            logger.error(
                "Worker [%s] failed for %s: %s",
                thread_name, execution_id[:8], exc, exc_info=True,
            )
            return ScanExecutionResult(
                execution_id=execution_id,
                success=False,
                error_message=str(exc),
            )

    # ==================================================================
    # INTERNAL: API call helpers (used by _worker_execute)
    # ==================================================================

    def _call_responses_api(
        self,
        model: str,
        prompt_text: str,
        temperature: float,
    ) -> Tuple[str, int, int, int]:
        """
        Call OpenAI Responses API with web search enabled.

        Returns (response_text, total_tokens, prompt_tokens, completion_tokens).
        """
        # Avoid reasoning models for web search (they burn tokens on CoT)
        ws_model = model if 'gpt-5-mini' not in model.lower() else 'gpt-4o-mini'

        response = self.client.responses.create(
            model=ws_model,
            tools=[{"type": "web_search"}],
            instructions=self.SYSTEM_PROMPT,
            input=prompt_text,
            max_output_tokens=1000,
            temperature=temperature,
        )

        response_text = response.output_text
        tokens_used = 0
        prompt_tokens = 0
        completion_tokens = 0

        if hasattr(response, 'usage') and response.usage:
            tokens_used = getattr(response.usage, 'total_tokens', 0)
            prompt_tokens = (
                getattr(response.usage, 'prompt_tokens', 0)
                or getattr(response.usage, 'input_tokens', 0)
                or 0
            )
            completion_tokens = (
                getattr(response.usage, 'completion_tokens', 0)
                or getattr(response.usage, 'output_tokens', 0)
                or 0
            )
        else:
            # Rough estimate when usage data is missing
            tokens_used = len(prompt_text.split()) + len(response_text.split())
            prompt_tokens = len(prompt_text.split())
            completion_tokens = len(response_text.split())

        return response_text, tokens_used, prompt_tokens, completion_tokens

    def _call_chat_completions(
        self,
        model: str,
        prompt_text: str,
        temperature: float,
    ) -> Tuple[str, int, int, int]:
        """
        Call OpenAI Chat Completions API (no web search).

        Returns (response_text, total_tokens, prompt_tokens, completion_tokens).
        """
        # Avoid reasoning models that waste tokens on chain-of-thought
        fallback_model = model if 'gpt-5-mini' not in model.lower() else 'gpt-4o-mini'

        response = self.client.chat.completions.create(
            model=fallback_model,
            messages=[
                {"role": "system", "content": self.SYSTEM_PROMPT},
                {"role": "user", "content": prompt_text},
            ],
            max_completion_tokens=1000,
            temperature=temperature,
        )

        response_text = response.choices[0].message.content or ""
        tokens_used = response.usage.total_tokens
        prompt_tokens = response.usage.prompt_tokens
        completion_tokens = response.usage.completion_tokens

        return response_text, tokens_used, prompt_tokens, completion_tokens

    def _should_use_web_search(self, model: str) -> bool:
        """
        Determine whether to use web search for a given model.

        Web search is enabled for all OpenAI models to get current brand
        recommendations. Without web search, models return stale training
        data which doesn't reflect recent brand launches or market changes.
        """
        model_lower = model.lower()
        return (
            'gpt-5' in model_lower
            or 'gpt-4o' in model_lower
            or 'gpt-4.1' in model_lower
        )

    # ==================================================================
    # INTERNAL: Cost calculation
    # ==================================================================

    def _calculate_cost(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> Decimal:
        """
        Calculate the estimated cost for a single execution based on model pricing.

        Looks up the model in TIER_A_MODELS first, then TIER_B_MODELS.
        Falls back to TIER_A if the model is not found in either.
        """
        # Find pricing for this model
        if model in self.TIER_A_MODELS:
            pricing = self.TIER_A_MODELS[model]
        elif model in self.TIER_B_MODELS:
            pricing = self.TIER_B_MODELS[model]
        else:
            # Default to cheapest tier for unknown models
            logger.warning(
                "Unknown model '%s' -- using default TIER_A pricing.", model,
            )
            pricing = list(self.TIER_A_MODELS.values())[0]

        prompt_cost = (
            Decimal(prompt_tokens) / Decimal('1000000')
        ) * pricing['prompt_cost_per_1m']
        completion_cost = (
            Decimal(completion_tokens) / Decimal('1000000')
        ) * pricing['completion_cost_per_1m']

        base_cost = prompt_cost + completion_cost

        # Add web search tool call cost ($10/1K calls = $0.01 per call)
        # Ref: OpenAI Responses API web_search tool pricing (Feb 2026)
        if self._should_use_web_search(model):
            base_cost += Decimal('0.01')

        return base_cost

    # ==================================================================
    # INTERNAL: Helpers
    # ==================================================================

    def _build_work_items(
        self,
        executions: List[CategoryScanExecution],
        scan: CategoryScan,
    ) -> List[Dict[str, Any]]:
        """
        Build lightweight work item dicts from execution ORM objects.

        These dicts are passed to worker threads, which must not touch
        the Django ORM.  All necessary data is extracted here.
        """
        work_items = []
        for execution in executions:
            work_items.append({
                'execution_id': str(execution.id),
                'prompt_text': execution.prompt.text,
                'model': execution.model,
                'temperature': float(execution.temperature),
                'intent_type': getattr(execution.prompt, 'intent_type', 'explain') or 'explain',
            })
        return work_items

    def _finalize_scan_status(
        self,
        scan: CategoryScan,
        completed: int,
        failed: int,
    ) -> None:
        """
        Determine and set the final scan status after execution.

        - All succeeded   -> 'completed' (ready for extraction)
        - Mixed results   -> 'completed' (partial data is still useful)
        - All failed      -> 'failed'
        """
        if failed == 0:
            # All prompts succeeded -- do NOT mark_completed here because
            # the caller may still need to run extraction and metrics.
            # Leave status as 'running' for execute_scan standalone calls,
            # or let run_full_scan advance through subsequent phases.
            logger.info(
                "Scan %s: all %d prompts succeeded (status stays '%s' "
                "until extraction/metrics complete or caller marks done).",
                scan.id, completed, scan.status,
            )
        elif completed > 0:
            # Partial success -- still useful for extraction
            logger.warning(
                "Scan %s: partial execution -- %d succeeded, %d failed.",
                scan.id, completed, failed,
            )
        else:
            # Total failure
            scan.mark_failed("All prompt executions failed")
            logger.error(
                "Scan %s: all %d executions failed.", scan.id, failed,
            )

    def _get_execution_summary_by_stage(
        self,
        scan: CategoryScan,
    ) -> Dict[str, Dict[str, int]]:
        """
        Get a breakdown of execution results grouped by prompt stage.

        Returns:
            {stage_name: {'total': N, 'completed': N, 'failed': N}}
        """
        from django.db.models import Count, Q

        stage_data = (
            scan.executions
            .values('prompt__stage')
            .annotate(
                total=Count('id'),
                completed=Count('id', filter=Q(status='completed')),
                failed=Count('id', filter=Q(status='failed')),
            )
        )

        result = {}
        for row in stage_data:
            stage = row['prompt__stage']
            result[stage] = {
                'total': row['total'],
                'completed': row['completed'],
                'failed': row['failed'],
            }
        return result
