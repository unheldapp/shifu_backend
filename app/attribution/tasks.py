"""Celery tasks for attribution tracing."""
import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=1, default_retry_delay=120)
def run_content_audit(self, sampling_run_id, brand_id, action_plan_id=None):
    """
    Run a full content audit for a brand after action plan generation.

    Triggered automatically after action plan generation or manually via API.
    This task handles Layers 2+3: Google Search audit + deep content analysis.
    """
    from app.sampling.models import SamplingRun
    from app.brand.models import Brand
    from app.action.models import ActionPlan
    from .services import ContentAuditService

    try:
        sampling_run = SamplingRun.objects.get(id=sampling_run_id)
        brand = Brand.objects.get(brand_id=brand_id)
        action_plan = None
        if action_plan_id:
            action_plan = ActionPlan.objects.get(id=action_plan_id)

        service = ContentAuditService()
        audit = service.run_audit(
            sampling_run=sampling_run,
            brand=brand,
            action_plan=action_plan,
            verbose=True,
        )

        logger.info(
            "Content audit completed for %s: %d gaps, cost=$%.4f",
            brand.name, audit.content_gap_count, audit.total_cost_usd,
        )

        return {
            'status': 'success',
            'audit_id': str(audit.id),
            'gap_count': audit.content_gap_count,
            'web_presence_score': audit.brand_web_presence_score,
            'total_cost': float(audit.total_cost_usd),
        }

    except Exception as exc:
        logger.exception("Content audit failed: %s", exc)
        raise self.retry(exc=exc)
