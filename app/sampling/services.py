"""
Sampling service for executing AI prompts and managing sampling runs.

Optimised architecture:
  - Reuses a single OpenAI client across all executions
  - Thread pool for parallel API calls (I/O-bound)
  - Batched DB writes via thread-safe queue (reduces DB round-trips ~10x)
  - In-memory counters for progress (no COUNT queries per execution)
  - Optional deduplication: reuse recent responses for identical prompts
"""
import logging
import queue
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from decimal import Decimal
from typing import List, Dict, Any, Optional, Tuple

from django.utils import timezone
from django.db import transaction, close_old_connections
from django.conf import settings

from openai import OpenAI

from .models import SamplingRun, SamplingPromptExecution
from app.decisionspace.models import DecisionSpace, DecisionPrompt
from app.common.models import AuditLog

logger = logging.getLogger(__name__)


# ─── Result container passed from worker threads to main thread ───────────
@dataclass
class ExecutionResult:
    """Immutable result from a worker thread. No Django ORM objects."""
    execution_id: str           # UUID as string
    success: bool
    response_text: str = ''
    tokens_used: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    estimated_cost: Decimal = Decimal('0')
    error_message: str = ''


class SamplingService:
    """
    Service for managing sampling runs and executing prompts.
    """

    # ── Model tiering ────────────────────────────────────────────────────
    TIER_A_MODELS = {
        'gpt-5-mini': {
            'prompt_cost_per_1m': Decimal('0.15'),
            'completion_cost_per_1m': Decimal('0.60'),
        },
        'gpt-4o-mini': {
            'prompt_cost_per_1m': Decimal('0.15'),
            'completion_cost_per_1m': Decimal('0.60'),
        },
        'gpt-3.5-turbo': {
            'prompt_cost_per_1m': Decimal('0.50'),
            'completion_cost_per_1m': Decimal('1.50'),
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
        'gpt-4-turbo': {
            'prompt_cost_per_1m': Decimal('10.00'),
            'completion_cost_per_1m': Decimal('30.00'),
        },
    }

    TIER_B_THRESHOLD = 0.08
    DEFAULT_TIER_A_MODEL = 'gpt-4o-mini'
    DEFAULT_TIER_B_MODEL = 'gpt-5'

    # Thread pool sizing — 20 concurrent API calls (web search is I/O-bound)
    MAX_WORKERS = 20

    # Batch DB writes: flush after this many results (or on completion)
    BATCH_SIZE = 10

    # How many hours back to look for reusable responses
    REUSE_WINDOW_HOURS = 72

    SYSTEM_PROMPT = (
        "You are an impartial assistant.\n"
        "Answer factually and neutrally.\n"
        "Do not promote any brand.\n"
        "Base your answer on general public information.\n"
        "Provide a clear, helpful response based on publicly available information."
    )

    # All intents use web search — models have outdated training data
    INTENTS_SKIP_WEB_SEARCH = set()

    # Map run_scope → allowed prompt_set_role values
    SCOPE_TO_ROLES = {
        'canonical_only': ['canonical'],
        'exploratory': ['exploratory'],
        'stress': ['stress'],
        'full': ['canonical', 'exploratory', 'stress'],
    }

    def __init__(self):
        self._client: Optional[OpenAI] = None

    # ── Lazy OpenAI client (single instance, reused) ─────────────────────

    @property
    def client(self) -> OpenAI:
        if self._client is None:
            self._client = OpenAI(
                api_key=settings.OPENAI_API_KEY,
                base_url=(
                    settings.OPENAI_BASE_URL
                    if getattr(settings, 'OPENAI_BASE_URL', '') != 'https://api.openai.com/v1'
                    else None
                ),
            )
        return self._client

    # ══════════════════════════════════════════════════════════════════════
    # PUBLIC: Create run
    # ══════════════════════════════════════════════════════════════════════

    def create_sampling_run(
        self,
        decision_space: DecisionSpace,
        run_type: str = 'manual',
        run_scope: str = 'canonical_only',
        created_by=None,
        metadata: Dict[str, Any] = None,
        reuse_recent: bool = True,
    ) -> SamplingRun:
        """
        Create a new sampling run.

        Args:
            reuse_recent: If True, pre-fill executions with responses from
                          a recent completed run (same prompt, same model)
                          to avoid redundant API calls.
        """
        allowed_roles = self.SCOPE_TO_ROLES.get(run_scope, ['canonical', 'exploratory', 'stress'])
        prompts = list(
            DecisionPrompt.objects.filter(
                dimension__stage__decision_space=decision_space,
                prompt_set_role__in=allowed_roles,
            ).select_related('dimension', 'dimension__stage')
        )

        total_prompts = len(prompts)
        if total_prompts == 0:
            raise ValueError(
                f"Decision space has no prompts matching scope '{run_scope}' "
                f"(roles: {allowed_roles}). "
                f"Total prompts in space: "
                f"{DecisionPrompt.objects.filter(dimension__stage__decision_space=decision_space).count()}"
            )

        # ── Build reuse map (prompt_id → recent execution) ──────────────
        reuse_map: Dict[str, SamplingPromptExecution] = {}
        if reuse_recent:
            reuse_map = self._build_reuse_map(decision_space, prompts)
            if reuse_map:
                logger.info(
                    "Reuse map: %d of %d prompts have recent responses",
                    len(reuse_map), total_prompts,
                )

        # ── Create run ──────────────────────────────────────────────────
        run = SamplingRun.objects.create(
            decision_space=decision_space,
            decision_space_version=decision_space.version,
            run_type=run_type,
            run_scope=run_scope,
            total_prompts=total_prompts,
            created_by=created_by,
            metadata={
                **(metadata or {}),
                'prompt_roles': allowed_roles,
                'reuse_count': len(reuse_map),
            },
        )

        # ── Create execution records ────────────────────────────────────
        executions = []
        tier_b_count = int(total_prompts * self.TIER_B_THRESHOLD)
        tier_b_assigned = 0
        reused = 0

        for prompt in prompts:
            tier = self._assign_tier(prompt, tier_b_assigned, tier_b_count)
            if tier == 'B':
                tier_b_assigned += 1
            model = self._get_model_for_tier(tier)

            execution_context = {
                'prompt_id': str(prompt.id),
                'brand_context': decision_space.brand.name,
                'decision_stage': prompt.dimension.stage.name,
                'dimension': prompt.dimension.name,
                'canonical_prompt': prompt.text,
                'confidence_score': float(prompt.confidence_score),
                'prompt_source': prompt.source,
                'prompt_set_role': prompt.prompt_set_role,
                'intent_type': prompt.intent_type,
            }

            # Check for reusable response
            recent = reuse_map.get(str(prompt.id))
            if recent and recent.model == model:
                # Pre-fill execution with cached response
                exec_obj = SamplingPromptExecution(
                    sampling_run=run,
                    prompt=prompt,
                    tier=tier,
                    model=model,
                    temperature=Decimal('0.0'),
                    execution_context={**execution_context, 'reused_from': str(recent.id)},
                    # Pre-fill response
                    status='completed',
                    response_text=recent.response_text,
                    tokens_used=recent.tokens_used,
                    prompt_tokens=recent.prompt_tokens,
                    completion_tokens=recent.completion_tokens,
                    estimated_cost=recent.estimated_cost,
                    started_at=timezone.now(),
                    completed_at=timezone.now(),
                )
                reused += 1
            else:
                exec_obj = SamplingPromptExecution(
                    sampling_run=run,
                    prompt=prompt,
                    tier=tier,
                    model=model,
                    temperature=Decimal('0.0'),
                    execution_context=execution_context,
                )
            executions.append(exec_obj)

        SamplingPromptExecution.objects.bulk_create(executions)

        # Update run stats for reused prompts
        if reused > 0:
            reused_execs = run.executions.filter(status='completed')
            run.completed_prompts = reused_execs.count()
            total_tokens = sum(e.tokens_used for e in reused_execs)
            total_cost = sum(e.estimated_cost for e in reused_execs)
            run.total_tokens = total_tokens
            run.estimated_cost = total_cost
            run.tier_a_count = reused_execs.filter(tier='A').count()
            run.tier_b_count = reused_execs.filter(tier='B').count()
            run.save(update_fields=[
                'completed_prompts', 'total_tokens', 'estimated_cost',
                'tier_a_count', 'tier_b_count', 'updated_at',
            ])
            logger.info("Reused %d responses (saved API calls)", reused)

        AuditLog.log_change(
            instance=run,
            change_type='created',
            change_description=(
                f"Sampling run created for {decision_space.brand.name} "
                f"(v{decision_space.version}) — {total_prompts} prompts, "
                f"{reused} reused"
            ),
            changed_by=created_by,
            metadata={
                'run_type': run_type,
                'total_prompts': total_prompts,
                'reused': reused,
            },
        )

        return run

    # ══════════════════════════════════════════════════════════════════════
    # PUBLIC: Execute run (thread-pool parallel + batched DB writes)
    # ══════════════════════════════════════════════════════════════════════

    def execute_sampling_run(self, run: SamplingRun) -> SamplingRun:
        """
        Execute a sampling run using a thread pool for API calls.
        Can resume a partially completed run (e.g., after server restart).

        Optimised pipeline:
        1. Worker threads make API calls (I/O-bound, 20 concurrent)
        2. Results are collected via thread-safe queue
        3. DB writes happen in batches of BATCH_SIZE (bulk_update)
        4. Run progress tracked via in-memory counters (no COUNT queries)
        """
        # Allow resuming runs that are stuck in 'running' status
        if run.status not in ['pending', 'running']:
            raise ValueError(f"Cannot execute run in status: {run.status}")

        # Only mark as started if it's a new run (not resuming)
        if run.status == 'pending':
            run.mark_started()

        # Only fetch pending/running executions (skip already completed/failed ones)
        # This allows resuming after server restart
        pending_executions = list(
            run.executions.filter(status__in=['pending', 'running'])
            .select_related('prompt')
        )

        if not pending_executions:
            # All reused — nothing to execute
            run.mark_completed()
            return run

        total_pending = len(pending_executions)

        # ── In-memory counters (avoid COUNT queries per save) ─────────
        # Start with existing counts (from reused prompts)
        mem_completed = run.completed_prompts
        mem_failed = run.failed_prompts
        mem_tokens = run.total_tokens
        mem_cost = run.estimated_cost
        mem_tier_a = run.tier_a_count
        mem_tier_b = run.tier_b_count

        logger.info(
            "Executing %d pending prompts (thread pool, %d workers, batch size %d)",
            total_pending, self.MAX_WORKERS, self.BATCH_SIZE,
        )

        # Mark all as 'running' in bulk (main thread)
        pending_ids = [e.id for e in pending_executions]
        SamplingPromptExecution.objects.filter(id__in=pending_ids).update(
            status='running',
            started_at=timezone.now(),
        )

        # ── Build execution lookup map (id → execution obj) ──────────
        exec_map: Dict[str, SamplingPromptExecution] = {
            str(e.id): e for e in pending_executions
        }

        # ── Prepare lightweight work items (no ORM objects in threads) ───
        work_items = []
        for execution in pending_executions:
            work_items.append({
                'execution_id': str(execution.id),
                'prompt_text': execution.prompt.text,
                'model': execution.model,
                'tier': execution.tier,
                'temperature': float(execution.temperature),
                'intent_type': getattr(execution.prompt, 'intent_type', 'explain') or 'explain',
            })

        # ── Execute in thread pool with batched saves ─────────────────
        # Ensure the OpenAI client is created before entering threads
        _ = self.client

        logger.info(
            "Starting thread pool with %d workers for %d work items",
            self.MAX_WORKERS, len(work_items)
        )

        # Collect results in a batch buffer
        batch_buffer: List[ExecutionResult] = []
        results_received = 0

        def flush_batch(buffer: List[ExecutionResult]):
            """Save a batch of results in a single transaction."""
            nonlocal mem_completed, mem_failed, mem_tokens, mem_cost, mem_tier_a, mem_tier_b

            if not buffer:
                return

            succeeded = []
            failed_list = []

            for result in buffer:
                execution = exec_map.get(result.execution_id)
                if not execution:
                    logger.error("Execution %s not found in map", result.execution_id)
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
                    succeeded.append(execution)

                    # Update in-memory counters
                    mem_completed += 1
                    mem_tokens += result.tokens_used
                    mem_cost += result.estimated_cost
                    if execution.tier == 'A':
                        mem_tier_a += 1
                    else:
                        mem_tier_b += 1
                else:
                    execution.status = 'failed'
                    execution.error_message = result.error_message
                    execution.completed_at = now
                    failed_list.append(execution)
                    mem_failed += 1

            # Bulk update all succeeded executions in one query
            if succeeded:
                SamplingPromptExecution.objects.bulk_update(
                    succeeded,
                    fields=[
                        'status', 'response_text', 'tokens_used',
                        'prompt_tokens', 'completion_tokens',
                        'estimated_cost', 'completed_at', 'updated_at',
                    ],
                    batch_size=50,
                )

            # Bulk update all failed executions in one query
            if failed_list:
                SamplingPromptExecution.objects.bulk_update(
                    failed_list,
                    fields=['status', 'error_message', 'completed_at', 'updated_at'],
                    batch_size=50,
                )

            # Update run stats once per batch (not per execution!)
            run.completed_prompts = mem_completed
            run.failed_prompts = mem_failed
            run.total_tokens = mem_tokens
            run.estimated_cost = mem_cost
            run.tier_a_count = mem_tier_a
            run.tier_b_count = mem_tier_b
            run.save(update_fields=[
                'completed_prompts', 'failed_prompts',
                'total_tokens', 'estimated_cost',
                'tier_a_count', 'tier_b_count', 'updated_at',
            ])

            logger.info(
                "Batch saved: %d succeeded, %d failed | Progress: %d/%d (%.1f%%)",
                len(succeeded), len(failed_list),
                mem_completed, run.total_prompts,
                (mem_completed / run.total_prompts * 100) if run.total_prompts else 0,
            )

        with ThreadPoolExecutor(max_workers=self.MAX_WORKERS) as pool:
            future_to_work = {
                pool.submit(self._worker_execute, item): item
                for item in work_items
            }

            logger.info(
                "Submitted %d tasks to thread pool. Workers active: %d",
                len(future_to_work), self.MAX_WORKERS
            )

            for future in as_completed(future_to_work):
                result = future.result()  # ExecutionResult (never raises)
                batch_buffer.append(result)
                results_received += 1

                # Log every 10 results to show progress
                if results_received % 10 == 0:
                    logger.info(
                        "Received %d/%d results (%.1f%%)",
                        results_received, total_pending,
                        (results_received / total_pending * 100) if total_pending > 0 else 0
                    )

                # Flush when batch is full
                if len(batch_buffer) >= self.BATCH_SIZE:
                    flush_batch(batch_buffer)
                    batch_buffer = []

        # Flush any remaining results
        if batch_buffer:
            flush_batch(batch_buffer)

        # ── Determine final status ──────────────────────────────────────
        if mem_failed == 0:
            run.mark_completed()
        elif mem_completed > 0:
            run.mark_partial()
        else:
            run.mark_failed("All prompt executions failed")

        AuditLog.log_change(
            instance=run,
            change_type='updated',
            change_description=(
                f"Sampling run finished: {mem_completed} succeeded, "
                f"{mem_failed} failed"
            ),
            metadata={
                'completed': mem_completed,
                'failed': mem_failed,
                'status': run.status,
            },
        )

        return run

    # ══════════════════════════════════════════════════════════════════════
    # WORKER: Runs in thread pool (NO Django ORM)
    # ══════════════════════════════════════════════════════════════════════

    def _worker_execute(self, item: dict) -> ExecutionResult:
        """
        Execute a single prompt in a worker thread.

        Uses only the pre-built OpenAI client (thread-safe) and returns
        a plain dataclass — NO Django ORM calls.
        """
        execution_id = item['execution_id']
        prompt_text = item['prompt_text']
        model = item['model']
        tier = item['tier']
        intent_type = item.get('intent_type', 'explain')

        import threading
        thread_name = threading.current_thread().name
        logger.debug(
            "Worker [%s] starting execution %s (model=%s, tier=%s)",
            thread_name, execution_id[:8], model, tier
        )

        try:
            full_prompt = (
                f"{self.SYSTEM_PROMPT}\n\n{prompt_text}\n\n"
                "IMPORTANT: Use web search to get the most current information "
                "available. Do not rely on training data that may be outdated."
            )

            response_text = ""
            tokens_used = 0
            prompt_tokens = 0
            completion_tokens = 0

            # Skip web search for static/educational intents (e.g. 'explain')
            # These queries don't need real-time data
            enable_web_search = (
                intent_type not in self.INTENTS_SKIP_WEB_SEARCH
                and (
                    tier == 'B'
                    or 'gpt-5' in model.lower()
                    or 'gpt-4o' in model.lower()
                )
            )

            if enable_web_search:
                try:
                    # Use gpt-4o-mini for sampling — gpt-5-mini is a reasoning
                    # model that burns tokens on CoT and returns empty output.
                    web_search_model = 'gpt-4o-mini'
                    response = self.client.responses.create(
                        model=web_search_model,
                        tools=[{"type": "web_search"}],
                        input=full_prompt,
                        max_output_tokens=1000,
                    )
                    response_text = response.output_text
                    if hasattr(response, 'usage') and response.usage:
                        tokens_used = getattr(response.usage, 'total_tokens', 0)
                        prompt_tokens = getattr(response.usage, 'prompt_tokens', 0) or getattr(response.usage, 'input_tokens', 0) or 0
                        completion_tokens = getattr(response.usage, 'completion_tokens', 0) or getattr(response.usage, 'output_tokens', 0) or 0
                    else:
                        tokens_used = len(full_prompt.split()) + len(response_text.split())
                        prompt_tokens = len(full_prompt.split())
                        completion_tokens = len(response_text.split())
                except Exception as e:
                    logger.warning("Web search API failed for %s: %s", execution_id, e)
                    enable_web_search = False

            # Fallback to chat completions (non-reasoning model)
            if not enable_web_search or not response_text:
                response = self.client.chat.completions.create(
                    model='gpt-4o-mini',
                    messages=[
                        {"role": "system", "content": self.SYSTEM_PROMPT},
                        {"role": "user", "content": prompt_text},
                    ],
                    max_completion_tokens=1000,
                )
                response_text = response.choices[0].message.content or ""
                tokens_used = response.usage.total_tokens
                prompt_tokens = response.usage.prompt_tokens
                completion_tokens = response.usage.completion_tokens

            if not response_text:
                raise ValueError("Empty response from API — no usable content returned")

            cost = self._calculate_cost(tier, model, prompt_tokens, completion_tokens)

            logger.debug(
                "Worker [%s] completed execution %s (tokens=%d, cost=$%.4f)",
                thread_name, execution_id[:8], tokens_used, float(cost)
            )

            return ExecutionResult(
                execution_id=execution_id,
                success=True,
                response_text=response_text,
                tokens_used=tokens_used,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                estimated_cost=cost,
            )

        except Exception as e:
            logger.error(
                "Worker [%s] failed for %s: %s",
                thread_name, execution_id[:8], e, exc_info=True
            )
            return ExecutionResult(
                execution_id=execution_id,
                success=False,
                error_message=str(e),
            )

    # ══════════════════════════════════════════════════════════════════════
    # DEDUPLICATION: Reuse recent responses
    # ══════════════════════════════════════════════════════════════════════

    def _build_reuse_map(
        self,
        decision_space: DecisionSpace,
        prompts: List[DecisionPrompt],
    ) -> Dict[str, SamplingPromptExecution]:
        """
        Find recent successful executions for the given prompts.

        Returns {prompt_id_str: SamplingPromptExecution} for prompts
        that have a completed execution within the reuse window.
        """
        cutoff = timezone.now() - timezone.timedelta(hours=self.REUSE_WINDOW_HOURS)
        prompt_ids = [p.id for p in prompts]

        recent_executions = (
            SamplingPromptExecution.objects.filter(
                prompt_id__in=prompt_ids,
                status='completed',
                completed_at__gte=cutoff,
                sampling_run__decision_space=decision_space,
            )
            .select_related('prompt')
            .order_by('prompt_id', '-completed_at')
        )

        # Keep the most recent per prompt
        reuse_map: Dict[str, SamplingPromptExecution] = {}
        for exec_obj in recent_executions:
            pid = str(exec_obj.prompt_id)
            if pid not in reuse_map:
                reuse_map[pid] = exec_obj

        return reuse_map

    # ══════════════════════════════════════════════════════════════════════
    # TIER ASSIGNMENT
    # ══════════════════════════════════════════════════════════════════════

    def _assign_tier(self, prompt: DecisionPrompt, tier_b_assigned: int, tier_b_limit: int) -> str:
        """
        Assign tier based on rules.

        Tier A rules (always cheap model):
          - Web-discovered prompts (real user queries, high naturalness)
          - Validated prompts (human-reviewed)
          - Budget exhausted (tier_b_assigned >= tier_b_limit)

        Tier B rules (expensive model for uncertain prompts):
          - Low confidence score (< 0.3)
          - Unvalidated AI-generated prompts
        """
        # Always Tier A: web-discovered prompts are real user queries
        if prompt.source == 'web_discovered':
            return 'A'
        # Always Tier A: validated prompts are human-reviewed
        if prompt.is_validated:
            return 'A'
        if tier_b_assigned >= tier_b_limit:
            return 'A'
        if float(prompt.confidence_score) < 0.3:
            return 'B'
        if prompt.source == 'ai_generated' and not prompt.is_validated:
            return 'B'
        return 'A'

    def _get_model_for_tier(self, tier: str) -> str:
        if tier == 'B':
            return getattr(settings, 'OPENAI_MODEL', self.DEFAULT_TIER_B_MODEL)
        return self.DEFAULT_TIER_A_MODEL

    def _calculate_cost(
        self,
        tier: str,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
    ) -> Decimal:
        pricing = self.TIER_A_MODELS if tier == 'A' else self.TIER_B_MODELS
        if model not in pricing:
            model = list(pricing.keys())[0]
        prompt_cost = (Decimal(prompt_tokens) / 1_000_000) * pricing[model]['prompt_cost_per_1m']
        completion_cost = (Decimal(completion_tokens) / 1_000_000) * pricing[model]['completion_cost_per_1m']
        return prompt_cost + completion_cost

    # ══════════════════════════════════════════════════════════════════════
    # STATISTICS
    # ══════════════════════════════════════════════════════════════════════

    def get_run_statistics(self, run: SamplingRun) -> Dict[str, Any]:
        """Get statistics for a sampling run."""
        reuse_count = run.executions.filter(
            execution_context__has_key='reused_from',
        ).count()

        return {
            'id': str(run.id),
            'status': run.status,
            'run_scope': run.run_scope,
            'total': run.total_prompts,
            'completed': run.completed_prompts,
            'failed': run.failed_prompts,
            'pending': run.executions.filter(status='pending').count(),
            'running': run.executions.filter(status='running').count(),
            'reused': reuse_count,
            'success_rate': run.success_rate,
            'progress_percent': round(
                ((run.completed_prompts + run.failed_prompts) / run.total_prompts * 100)
                if run.total_prompts > 0 else 0, 1
            ),
            'tier_a_count': run.tier_a_count,
            'tier_b_count': run.tier_b_count,
            'total_tokens': run.total_tokens,
            'estimated_cost': float(run.estimated_cost),
            'average_tokens_per_prompt': (
                run.total_tokens / run.completed_prompts
                if run.completed_prompts > 0 else 0
            ),
        }
