"""
API views for Competitor Analysis.
"""
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404

from app.accounts.mixins import OrgScopedQuerysetMixin

from .models import CompetitorAnalysis
from .serializers import CompetitorAnalysisSerializer, CompetitorAnalysisSummarySerializer
from .services import CompetitorAnalysisService
from app.sampling.models import SamplingRun
from app.brand.models import Brand


class CompetitorAnalysisViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """
    ViewSet for Competitor Analysis.
    Read-only - analyses are generated, not manually created.
    """
    queryset = CompetitorAnalysis.objects.all()
    serializer_class = CompetitorAnalysisSerializer
    permission_classes = [IsAuthenticated]
    org_filter_path = 'brand__organization'
    
    def get_queryset(self):
        """Filter by sampling_run, brand, or competitor."""
        queryset = super().get_queryset()
        
        sampling_run_id = self.request.query_params.get('sampling_run', None)
        brand_id = self.request.query_params.get('brand', None)
        competitor_id = self.request.query_params.get('competitor', None)
        
        if sampling_run_id:
            queryset = queryset.filter(sampling_run_id=sampling_run_id)
        
        if brand_id:
            queryset = queryset.filter(brand__brand_id=brand_id)
        
        if competitor_id:
            queryset = queryset.filter(competitor_id=competitor_id)
        
        return queryset.select_related(
            'sampling_run', 'competitor', 'brand', 'decision_space'
        ).order_by('-competitor_influence_score', '-share_of_voice')
    
    @action(detail=False, methods=['post'])
    def analyze_run(self, request):
        """
        Analyze competitors for a sampling run.
        
        Body:
            {
                "sampling_run_id": "uuid",
                "brand_id": "optional-brand-id"
            }
        """
        sampling_run_id = request.data.get('sampling_run_id')
        if not sampling_run_id:
            return Response(
                {'error': 'sampling_run_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        sampling_run = get_object_or_404(SamplingRun, id=sampling_run_id)
        
        brand_id = request.data.get('brand_id')
        brand = None
        if brand_id:
            brand = get_object_or_404(Brand, brand_id=brand_id)
        
        service = CompetitorAnalysisService()
        result = service.analyze_sampling_run(
            sampling_run=sampling_run,
            brand=brand,
            verbose=True
        )
        
        return Response(result, status=status.HTTP_200_OK)
    
    @action(detail=False, methods=['get'])
    def summary(self, request):
        """
        Get summary of competitor analyses for a sampling run.
        
        Query params:
            - sampling_run: UUID of sampling run (required)
            - brand: Brand ID (optional, defaults to decision_space.brand)
        """
        sampling_run_id = request.query_params.get('sampling_run')
        if not sampling_run_id:
            return Response(
                {'error': 'sampling_run query parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        sampling_run = get_object_or_404(SamplingRun, id=sampling_run_id)
        
        brand_id = request.query_params.get('brand')
        brand = None
        if brand_id:
            brand = get_object_or_404(Brand, brand_id=brand_id)
        
        service = CompetitorAnalysisService()
        summary = service.get_competitor_summary(
            sampling_run=sampling_run,
            brand=brand
        )
        
        serializer = CompetitorAnalysisSummarySerializer(summary)
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def details(self, request, pk=None):
        """
        Get detailed analysis for a specific competitor.
        Includes stage/dimension breakdown and sample mentions.
        """
        analysis = self.get_object()
        serializer = self.get_serializer(analysis)
        return Response(serializer.data)


