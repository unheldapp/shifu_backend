"""Celery tasks for brand enrichment."""
import logging

from celery import shared_task

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2, default_retry_delay=30)
def run_brand_enrichment(self, brand_pk):
    """Run AI enrichment pipeline for a brand."""
    from app.brand.models import Brand
    from app.brand.services import BrandEnrichmentService

    try:
        brand = Brand.objects.get(pk=brand_pk)
        service = BrandEnrichmentService()
        result = service.enrich_brand(brand)

        brand.refresh_from_db()
        brand.onboarding_status = 'active'
        brand.save(update_fields=['onboarding_status'])

        logger.info("Enrichment complete for brand %s: %s", brand.name, result)
        return {'status': 'success', 'brand_id': str(brand.brand_id)}
    except Exception as exc:
        logger.exception("Enrichment failed for brand_pk=%s: %s", brand_pk, exc)
        try:
            brand = Brand.objects.get(pk=brand_pk)
            brand.onboarding_status = 'in_progress'
            brand.enrichment_status = 'failed'
            brand.save(update_fields=['onboarding_status', 'enrichment_status'])
        except Exception:
            pass
        raise self.retry(exc=exc)


@shared_task(bind=True, max_retries=2, default_retry_delay=30)
def run_brand_re_enrichment(self, brand_pk):
    """Re-run AI enrichment on an existing brand."""
    from app.brand.models import Brand
    from app.brand.services import BrandEnrichmentService

    try:
        brand = Brand.objects.get(pk=brand_pk)
        service = BrandEnrichmentService()
        service.enrich_brand(brand)
        logger.info("Re-enrichment complete for brand %s", brand.name)
        return {'status': 'success', 'brand_id': str(brand.brand_id)}
    except Exception as exc:
        logger.exception("Re-enrichment failed for brand_pk=%s: %s", brand_pk, exc)
        try:
            brand = Brand.objects.get(pk=brand_pk)
            brand.enrichment_status = 'failed'
            brand.save(update_fields=['enrichment_status'])
        except Exception:
            pass
        raise self.retry(exc=exc)
