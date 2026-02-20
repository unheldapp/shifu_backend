import logging
import threading

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.conf import settings

from app.accounts.mixins import OrgScopedQuerysetMixin
from app.accounts.permissions import IsOrgMember, IsOrgViewer
from .models import Brand
from .serializers import BrandListSerializer, BrandDetailSerializer, BrandCreateSerializer
from .tasks import run_brand_enrichment, run_brand_re_enrichment

logger = logging.getLogger(__name__)


def _run_enrichment_sync(brand_pk):
    """Run enrichment synchronously in a background thread (Celery fallback)."""
    import django
    django.setup()
    from app.brand.models import Brand
    from app.brand.services import BrandEnrichmentService

    try:
        brand = Brand.objects.get(pk=brand_pk)
        service = BrandEnrichmentService()
        service.enrich_brand(brand)

        brand.refresh_from_db()
        brand.onboarding_status = 'active'
        brand.save(update_fields=['onboarding_status'])
        logger.info("Sync enrichment complete for brand pk=%s", brand_pk)
    except Exception as exc:
        logger.exception("Sync enrichment failed for brand pk=%s: %s", brand_pk, exc)
        try:
            brand = Brand.objects.get(pk=brand_pk)
            brand.onboarding_status = 'in_progress'
            brand.enrichment_status = 'failed'
            brand.save(update_fields=['onboarding_status', 'enrichment_status'])
        except Exception:
            pass


class BrandViewSet(OrgScopedQuerysetMixin, viewsets.ModelViewSet):
    """
    ViewSet for Brand CRUD operations and onboarding.

    Endpoints:
      POST   /api/brands/                    — Create a brand (starts onboarding)
      GET    /api/brands/                    — List all brands
      GET    /api/brands/{brand_id}/         — Brand detail (by brand_id)
      POST   /api/brands/{brand_id}/complete_onboarding/ — Trigger AI enrichment + activate
      POST   /api/brands/{brand_id}/enrich/        — Re-run AI enrichment
      GET    /api/brands/{brand_id}/enrichment_status/ — Check enrichment progress
      POST   /api/brands/{brand_id}/archive/       — Archive brand
      GET    /api/brands/{brand_id}/decision_spaces/ — List decision spaces
      GET    /api/brands/{brand_id}/competitors/   — List all competitors
    """
    queryset = Brand.objects.all()
    permission_classes = [IsAuthenticated]
    org_filter_path = 'organization'
    lookup_field = 'brand_id'  # Use brand_id instead of pk for URL lookup
    
    def get_serializer_class(self):
        if self.action == 'list':
            return BrandListSerializer
        elif self.action in ['create', 'update', 'partial_update']:
            return BrandCreateSerializer
        return BrandDetailSerializer
    
    def get_queryset(self):
        """Filter by various parameters."""
        queryset = super().get_queryset()
        
        # Filter by onboarding status
        onboarding_status = self.request.query_params.get('onboarding_status', None)
        if onboarding_status:
            queryset = queryset.filter(onboarding_status=onboarding_status)
        
        # Filter by industry
        industry = self.request.query_params.get('industry', None)
        if industry:
            queryset = queryset.filter(industry=industry)
        
        # Filter by brand_id
        brand_id = self.request.query_params.get('brand_id', None)
        if brand_id:
            queryset = queryset.filter(brand_id=brand_id)
        
        # Filter by country
        country = self.request.query_params.get('country', None)
        if country:
            queryset = queryset.filter(country__icontains=country)
        
        return queryset.select_related('created_by').prefetch_related('decision_spaces')

    def perform_create(self, serializer):
        """After creating a brand, set status to in_progress."""
        brand = serializer.save()
        brand.onboarding_status = 'in_progress'
        brand.save(update_fields=['onboarding_status'])
    
    @action(detail=True, methods=['post'])
    def complete_onboarding(self, request, **kwargs):
        """
        Complete brand onboarding: triggers AI enrichment pipeline.
        
        This is the main onboarding endpoint. It:
        1. Marks the brand as 'enriching'
        2. Kicks off AI enrichment in a background thread:
           - Web research for brand intelligence
           - Region-aware competitor discovery
           - Missing profile field fill
           - Auto-creation of decision space + prompts
        3. Returns immediately with the brand data + enrichment_status
        
        Poll /api/brands/{id}/enrichment_status/ to check progress.
        """
        brand = self.get_object()
        
        if brand.enrichment_status == 'running':
            return Response(
                {'error': 'Enrichment is already running for this brand.'},
                status=status.HTTP_409_CONFLICT,
            )
        
        # Update status
        brand.onboarding_status = 'enriching'
        brand.enrichment_status = 'running'
        brand.save(update_fields=['onboarding_status', 'enrichment_status'])

        # Try Celery first, fall back to sync thread if broker is unavailable
        dispatch_mode = 'celery'
        try:
            run_brand_enrichment.delay(brand.pk)
        except Exception as exc:
            logger.warning(
                "Celery dispatch failed (%s) — falling back to sync thread for brand %s",
                exc, brand.brand_id,
            )
            dispatch_mode = 'sync'
            thread = threading.Thread(
                target=_run_enrichment_sync,
                args=(brand.pk,),
                daemon=True,
            )
            thread.start()

        serializer = BrandDetailSerializer(brand)
        return Response({
            'message': 'Enrichment started. Poll enrichment_status endpoint to check progress.',
            'brand': serializer.data,
            'dispatch_mode': dispatch_mode,
        })
    
    @action(detail=True, methods=['get'])
    def enrichment_status(self, request, **kwargs):
        """Check the current enrichment status of a brand, including step-level progress."""
        brand = self.get_object()
        meta = brand.metadata or {}
        progress = meta.get('enrichment_progress', {})

        from .services import BrandEnrichmentService
        steps_def = BrandEnrichmentService.ENRICHMENT_STEPS
        steps_completed = progress.get('steps_completed', [])
        current_step = progress.get('current_step')

        steps = []
        for s in steps_def:
            if s['key'] in steps_completed:
                step_status = 'completed'
            elif s['key'] == current_step:
                step_status = 'running'
            else:
                step_status = 'pending'
            steps.append({
                'key': s['key'],
                'label': s['label'],
                'status': step_status,
            })

        return Response({
            'brand_id': brand.brand_id,
            'name': brand.name,
            'onboarding_status': brand.onboarding_status,
            'enrichment_status': brand.enrichment_status,
            'enriched_at': brand.enriched_at,
            'has_ai_enrichment': bool(brand.ai_enrichment),
            'has_decision_space': brand.decision_spaces.exists(),
            'decision_spaces_count': brand.decision_spaces.count(),
            'steps': steps,
            'completed_count': len(steps_completed),
            'total_steps': len(steps_def),
        })
    
    @action(detail=True, methods=['post'])
    def enrich(self, request, **kwargs):
        """
        Re-run AI enrichment on an existing brand.
        Useful for refreshing competitor data or brand intelligence.
        """
        brand = self.get_object()
        
        if brand.enrichment_status == 'running':
            return Response(
                {'error': 'Enrichment is already running.'},
                status=status.HTTP_409_CONFLICT,
            )
        
        brand.enrichment_status = 'running'
        brand.save(update_fields=['enrichment_status'])
        
        # Dispatch re-enrichment to Celery worker
        run_brand_re_enrichment.delay(brand.pk)
        
        return Response({
            'message': 'Re-enrichment started.',
            'enrichment_status': 'running',
        })
    
    @action(detail=True, methods=['post'])
    def archive(self, request, **kwargs):
        """Archive a brand."""
        brand = self.get_object()
        brand.onboarding_status = 'archived'
        brand.save()
        
        serializer = BrandDetailSerializer(brand)
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def decision_spaces(self, request, **kwargs):
        """Get all decision spaces for this brand."""
        brand = self.get_object()
        from app.decisionspace.serializers import DecisionSpaceListSerializer
        spaces = brand.decision_spaces.all()
        serializer = DecisionSpaceListSerializer(spaces, many=True)
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def competitors(self, request, **kwargs):
        """
        Get all competitors for this brand (from known_competitors + all decision spaces).
        """
        brand = self.get_object()

        # Known competitors (user-provided)
        known = [
            {'name': c, 'type': 'primary', 'source': 'user_provided'}
            for c in (brand.known_competitors or [])
        ]

        # AI-discovered competitors (from ALL decision spaces, deduplicated by name)
        ai_discovered = []
        seen_names = set()
        from app.decisionspace.models import CompetitorContext
        for comp in CompetitorContext.objects.filter(
            decision_space__brand=brand
        ).select_related('decision_space'):
            if comp.name.lower() in seen_names:
                continue
            seen_names.add(comp.name.lower())
            ai_discovered.append({
                'name': comp.name,
                'type': comp.competitor_type,
                'source': 'ai_discovered',
                'description': comp.metadata.get('description', '') if comp.metadata else '',
                'overlap_area': comp.metadata.get('overlap_area', '') if comp.metadata else '',
            })

        return Response({
            'brand': brand.name,
            'known_competitors': known,
            'ai_discovered_competitors': ai_discovered,
            'total': len(known) + len(ai_discovered),
        })
