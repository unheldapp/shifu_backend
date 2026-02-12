import logging

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from django.conf import settings

from .models import Brand
from .serializers import BrandListSerializer, BrandDetailSerializer, BrandCreateSerializer
from .tasks import run_brand_enrichment, run_brand_re_enrichment

logger = logging.getLogger(__name__)


class BrandViewSet(viewsets.ModelViewSet):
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
    permission_classes = [AllowAny] if settings.DEBUG else []
    lookup_field = 'brand_id'  # Use brand_id instead of pk for URL lookup
    
    def get_serializer_class(self):
        if self.action == 'list':
            return BrandListSerializer
        elif self.action in ['create', 'update', 'partial_update']:
            return BrandCreateSerializer
        return BrandDetailSerializer
    
    def get_queryset(self):
        """Filter by various parameters."""
        queryset = Brand.objects.all()
        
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
        
        # Dispatch enrichment to Celery worker
        run_brand_enrichment.delay(brand.pk)
        
        serializer = BrandDetailSerializer(brand)
        return Response({
            'message': 'Enrichment started. Poll enrichment_status endpoint to check progress.',
            'brand': serializer.data,
        })
    
    @action(detail=True, methods=['get'])
    def enrichment_status(self, request, **kwargs):
        """Check the current enrichment status of a brand."""
        brand = self.get_object()
        return Response({
            'brand_id': brand.brand_id,
            'name': brand.name,
            'onboarding_status': brand.onboarding_status,
            'enrichment_status': brand.enrichment_status,
            'enriched_at': brand.enriched_at,
            'has_ai_enrichment': bool(brand.ai_enrichment),
            'has_decision_space': brand.decision_spaces.exists(),
            'decision_spaces_count': brand.decision_spaces.count(),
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
        Get all competitors for this brand (from known_competitors + DB).
        """
        brand = self.get_object()
        
        # Known competitors (user-provided)
        known = [
            {'name': c, 'type': 'primary', 'source': 'user_provided'}
            for c in (brand.known_competitors or [])
        ]
        
        # AI-discovered competitors (from active decision space)
        ai_discovered = []
        active_space = brand.active_decision_space
        if active_space:
            from app.decisionspace.models import CompetitorContext
            for comp in CompetitorContext.objects.filter(decision_space=active_space):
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
