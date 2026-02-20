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

        brand = run.decision_space.brand

        # Step 3: Framing detection — classify responses into DecisionSignals
        try:
            from app.framing.services import FramingDetectionService
            framing_result = FramingDetectionService().classify_sampling_run(run, brand)
            logger.info("Framing detection for run %s: %s", run_id, framing_result)
        except Exception as framing_exc:
            logger.exception("Framing detection failed for run %s: %s", run_id, framing_exc)

        # Step 3b: Competitor analysis — aggregate competitor metrics from responses
        try:
            from app.competitor.services import CompetitorAnalysisService
            comp_result = CompetitorAnalysisService().analyze_sampling_run(run, brand)
            logger.info("Competitor analysis for run %s: %s", run_id, comp_result)
        except Exception as comp_exc:
            logger.exception("Competitor analysis failed for run %s: %s", run_id, comp_exc)

        # Step 4: Influence modeling — compute InfluenceScores from signals
        try:
            from app.influence.services import InfluenceModelingService
            influence_result = InfluenceModelingService().compute_influence(run, brand)
            logger.info("Influence modeling for run %s: %s", run_id, influence_result)
        except Exception as influence_exc:
            logger.exception("Influence modeling failed for run %s: %s", run_id, influence_exc)

        # Step 5: Action engine — generate ActionPlans from signals + scores
        try:
            from app.action.services import ActionEngineService
            action_result = ActionEngineService().generate_action_plan(run, brand)
            logger.info("Action plan generation for run %s: %s", run_id, action_result)
        except Exception as action_exc:
            logger.exception("Action plan generation failed for run %s: %s", run_id, action_exc)

        # Step 6: Vulnerability analysis — detect prompt vulnerabilities from signals
        try:
            from app.analytics.services import VulnerabilityAnalysisService
            vuln_result = VulnerabilityAnalysisService.analyze_run(run, brand)
            logger.info("Vulnerability analysis for run %s: %s", run_id, vuln_result)
        except Exception as vuln_exc:
            logger.exception("Vulnerability analysis failed for run %s: %s", run_id, vuln_exc)

        # Step 7: Record cross-run trends and intelligence (after vulns for accurate RunSummary)
        try:
            from app.analytics.trend_service import TrendService
            trend_results = TrendService().record_trends(run, brand)
            logger.info("Trend recording for run %s: %s", run_id, trend_results)
        except Exception as trend_exc:
            logger.exception("Trend recording failed for run %s: %s", run_id, trend_exc)

        return {'status': 'success', 'run_id': str(run_id)}
    except Exception as exc:
        logger.exception("Sampling run %s failed: %s", run_id, exc)
        raise self.retry(exc=exc)
