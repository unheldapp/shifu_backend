"""Celery tasks for sampling run execution."""
import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=1, default_retry_delay=60)
def execute_sampling_run(self, run_id):
    """Execute a sampling run (all pending prompt executions)."""
    from app.sampling.models import SamplingRun
    from app.sampling.services import SamplingService

    try:
        run = SamplingRun.objects.get(id=run_id)
        service = SamplingService()
        service.execute_sampling_run(run)
        logger.info("Sampling run %s completed", run_id)
        return {'status': 'success', 'run_id': str(run_id)}
    except Exception as exc:
        logger.exception("Sampling run %s failed: %s", run_id, exc)
        raise self.retry(exc=exc)
