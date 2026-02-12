from rest_framework import viewsets, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticatedOrReadOnly
from django.conf import settings
from django.shortcuts import get_object_or_404

from .models import DecisionSignal, FramingAnalysis
from .serializers import (
    DecisionSignalSerializer,
    DecisionSignalListSerializer,
    DecisionSignalDetailSerializer
)
from .services import FramingDetectionService
from app.sampling.models import SamplingRun
from app.brand.models import Brand


class SignalPagination(PageNumberPagination):
    page_size = 50
    page_size_query_param = 'page_size'
    max_page_size = 500


class DecisionSignalViewSet(viewsets.ReadOnlyModelViewSet):
    """
    ViewSet for querying decision signals.
    Signals are immutable - created only through classification.
    """
    queryset = DecisionSignal.objects.all()
    pagination_class = SignalPagination
    permission_classes = [AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly]
    
    def get_serializer_class(self):
        if self.action == 'list':
            return DecisionSignalListSerializer
        return DecisionSignalDetailSerializer
    
    def get_queryset(self):
        """Filter by various parameters."""
        queryset = DecisionSignal.objects.all()
        
        # Filter by brand (using brand__brand_id since brand_id is on Brand model)
        brand_id = self.request.query_params.get('brand', None)
        if brand_id:
            queryset = queryset.filter(brand__brand_id=brand_id)
        
        # Also support run_id parameter (alias for sampling_run)
        run_id = self.request.query_params.get('run_id', None)
        if run_id:
            queryset = queryset.filter(sampling_run_id=run_id)
        
        # Filter by sampling run
        sampling_run_id = self.request.query_params.get('sampling_run', None)
        if sampling_run_id:
            queryset = queryset.filter(sampling_run_id=sampling_run_id)
        
        # Filter by prompt
        prompt_id = self.request.query_params.get('prompt', None)
        if prompt_id:
            queryset = queryset.filter(prompt_id=prompt_id)
        
        # Filter by brand_mentioned
        brand_mentioned = self.request.query_params.get('brand_mentioned', None)
        if brand_mentioned:
            queryset = queryset.filter(brand_mentioned=brand_mentioned)
        
        # Filter by framing
        framing = self.request.query_params.get('framing', None)
        if framing:
            queryset = queryset.filter(framing=framing)
        
        # Filter by omission_flag
        omission_flag = self.request.query_params.get('omission_flag', None)
        if omission_flag is not None:
            queryset = queryset.filter(omission_flag=omission_flag.lower() == 'true')
        
        return queryset.select_related(
            'brand', 'prompt', 'prompt__dimension', 'prompt__dimension__stage',
            'decision_space', 'sampling_run', 'sampling_execution'
        )


@api_view(['POST'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def classify_sampling_run(request, run_id):
    """
    Trigger classification for a sampling run.
    
    POST /api/framing/runs/{run_id}/classify/
    Body (optional):
    {
        "brand_id": "optional-brand-id"  # If not provided, uses decision_space.brand
    }
    """
    sampling_run = get_object_or_404(SamplingRun, id=run_id)
    
    if sampling_run.status not in ['completed', 'partial']:
        return Response(
            {'error': f'Cannot classify sampling run with status: {sampling_run.status}. Run must be completed or partial.'},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    # Get brand (from request or use decision_space.brand)
    brand = None
    brand_id = request.data.get('brand_id')
    if brand_id:
        brand = get_object_or_404(Brand, brand_id=brand_id)
    else:
        brand = sampling_run.decision_space.brand
    
    if not brand:
        return Response(
            {'error': 'No brand specified and decision space has no brand'},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    try:
        service = FramingDetectionService()
        stats = service.classify_sampling_run(sampling_run, brand)
        
        return Response({
            'message': f'Classification completed for sampling run {run_id}',
            'statistics': stats
        })
    except Exception as e:
        return Response(
            {'error': str(e)},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )


@api_view(['GET'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def get_brand_signals(request, brand_id):
    """
    Get all signals for a specific brand.
    
    GET /api/framing/brands/{brand_id}/signals/
    """
    
    brand = get_object_or_404(Brand, brand_id=brand_id)
    signals = DecisionSignal.objects.filter(brand=brand).select_related(
        'prompt', 'decision_space', 'sampling_run'
    )
    
    serializer = DecisionSignalListSerializer(signals, many=True)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def get_run_signals(request, run_id):
    """
    Get all signals for a specific sampling run.
    
    GET /api/framing/runs/{run_id}/signals/
    """
    
    sampling_run = get_object_or_404(SamplingRun, id=run_id)
    signals = DecisionSignal.objects.filter(sampling_run=sampling_run).select_related(
        'brand', 'prompt', 'decision_space'
    )
    
    serializer = DecisionSignalListSerializer(signals, many=True)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def get_framing_analysis(request, run_id):
    """
    Get framing analysis for a sampling run and brand.
    
    GET /api/framing/runs/{run_id}/analysis/
    Query params: brand (brand_id)
    """
    sampling_run = get_object_or_404(SamplingRun, id=run_id)
    
    brand_id = request.query_params.get('brand')
    if not brand_id:
        # Try to get brand from decision space
        if sampling_run.decision_space and sampling_run.decision_space.brand:
            brand = sampling_run.decision_space.brand
        else:
            return Response(
                {'error': 'brand query parameter is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
    else:
        brand = get_object_or_404(Brand, brand_id=brand_id)
    
    try:
        analysis = FramingAnalysis.objects.get(sampling_run=sampling_run, brand=brand)
        return Response({
            'id': str(analysis.id),
            'sampling_run_id': str(analysis.sampling_run.id),
            'brand_id': analysis.brand.brand_id,
            'brand_name': analysis.brand.name,
            'executive_summary': analysis.executive_summary,
            'brand_visibility_score': analysis.brand_visibility_score,
            'key_insights': analysis.key_insights,
            'risk_areas': analysis.risk_areas,
            'recommendations': analysis.recommendations,
            'stage_analysis': analysis.stage_analysis,
            'prompt_type_analysis': analysis.prompt_type_analysis,
            'analysis_model': analysis.analysis_model,
            'created_at': analysis.created_at.isoformat() if analysis.created_at else None,
            'updated_at': analysis.updated_at.isoformat() if analysis.updated_at else None,
        })
    except FramingAnalysis.DoesNotExist:
        return Response(
            {'error': 'Framing analysis not found for this run and brand. Run classification first.'},
            status=status.HTTP_404_NOT_FOUND
        )

