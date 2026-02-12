from rest_framework import viewsets, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticatedOrReadOnly
from django.conf import settings
from django.shortcuts import get_object_or_404

from .models import InfluenceScore, InfluenceDriver
from .serializers import (
    InfluenceScoreListSerializer,
    InfluenceScoreDetailSerializer,
    InfluenceDriverSerializer,
)
from .services import InfluenceModelingService
from app.sampling.models import SamplingRun
from app.brand.models import Brand


class InfluenceScoreViewSet(viewsets.ReadOnlyModelViewSet):
    """
    ViewSet for querying influence scores.
    Scores are immutable — created only through computation.
    """
    queryset = InfluenceScore.objects.all()
    permission_classes = [AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly]

    def get_serializer_class(self):
        if self.action == 'list':
            return InfluenceScoreListSerializer
        return InfluenceScoreDetailSerializer

    def get_queryset(self):
        queryset = InfluenceScore.objects.all()

        brand_id = self.request.query_params.get('brand')
        if brand_id:
            # Filter by brand__brand_id since brand_id is a field on Brand model
            queryset = queryset.filter(brand__brand_id=brand_id)

        run_id = self.request.query_params.get('sampling_run')
        if run_id:
            queryset = queryset.filter(sampling_run_id=run_id)

        level = self.request.query_params.get('level')
        if level:
            queryset = queryset.filter(level=level)

        return queryset.select_related('brand', 'sampling_run', 'decision_space')


@api_view(['POST'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def compute_influence(request, run_id):
    """
    Trigger influence computation for a sampling run.

    POST /api/influence/runs/{run_id}/compute/
    Body (optional):
    {
        "brand_id": "optional-brand-id",
        "verbose": true
    }
    """
    sampling_run = get_object_or_404(SamplingRun, id=run_id)

    if sampling_run.status not in ['completed', 'partial']:
        return Response(
            {'error': f'Cannot compute influence for run with status: {sampling_run.status}. '
                      f'Run must be completed or partial.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    brand = None
    brand_id = request.data.get('brand_id')
    if brand_id:
        brand = get_object_or_404(Brand, brand_id=brand_id)
    else:
        brand = sampling_run.decision_space.brand

    if not brand:
        return Response(
            {'error': 'No brand specified and decision space has no brand.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    verbose = request.data.get('verbose', False)

    try:
        service = InfluenceModelingService()
        summary = service.compute_influence(sampling_run, brand, verbose=verbose)

        return Response({
            'message': f'Influence computation completed for run {run_id}',
            'summary': summary,
        })
    except Exception as e:
        return Response(
            {'error': str(e)},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@api_view(['GET'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def get_brand_scores(request, brand_id):
    """
    Get influence scores for a brand (latest run by default).

    GET /api/influence/brands/{brand_id}/scores/
    Query params: level, run_id
    """
    brand = get_object_or_404(Brand, brand_id=brand_id)

    scores = InfluenceScore.objects.filter(brand=brand)

    # Optionally filter by run
    run_id = request.query_params.get('run_id')
    if run_id:
        scores = scores.filter(sampling_run_id=run_id)
    else:
        # Get latest run that has influence scores
        latest = scores.order_by('-created_at').first()
        if latest:
            scores = scores.filter(sampling_run=latest.sampling_run)

    # Optionally filter by level
    level = request.query_params.get('level')
    if level:
        scores = scores.filter(level=level)

    serializer = InfluenceScoreListSerializer(scores, many=True)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def get_run_scores(request, run_id):
    """
    Get all influence scores for a sampling run.

    GET /api/influence/runs/{run_id}/scores/
    Query params: level
    """
    sampling_run = get_object_or_404(SamplingRun, id=run_id)
    scores = InfluenceScore.objects.filter(sampling_run=sampling_run)

    level = request.query_params.get('level')
    if level:
        scores = scores.filter(level=level)

    serializer = InfluenceScoreListSerializer(scores, many=True)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def get_score_drivers(request, score_id):
    """
    Get the drivers for a specific influence score.

    GET /api/influence/scores/{score_id}/drivers/
    """
    score = get_object_or_404(InfluenceScore, id=score_id)
    drivers = InfluenceDriver.objects.filter(influence_score=score)
    serializer = InfluenceDriverSerializer(drivers, many=True)
    return Response({
        'score': InfluenceScoreDetailSerializer(score).data,
        'drivers': serializer.data,
    })

