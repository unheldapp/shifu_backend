from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.brand.models import Brand
from app.sampling.models import SamplingRun
from .models import PromptVulnerability, NarrativeSnapshot, CompetitiveAlert, CompetitorTrend, RunSummary
from .serializers import (
    PromptVulnerabilitySerializer, NarrativeSnapshotSerializer,
    NarrativeSnapshotListSerializer, CompetitiveAlertSerializer,
    CompetitorTrendSerializer, RunSummarySerializer,
)
from .services import VulnerabilityAnalysisService, NarrativeTrackingService, AlertService


def _resolve_brand(brand_id_or_slug):
    """Resolve brand by numeric ID or brand_id slug."""
    try:
        return Brand.objects.get(pk=int(brand_id_or_slug))
    except (ValueError, TypeError):
        return Brand.objects.get(brand_id=brand_id_or_slug)


# ── Vulnerability endpoints ──────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def vulnerability_list(request):
    qs = PromptVulnerability.objects.select_related('brand', 'prompt', 'dimension', 'stage')
    brand_param = request.query_params.get('brand')
    if brand_param:
        try:
            brand = _resolve_brand(brand_param)
            qs = qs.filter(brand=brand)
        except Brand.DoesNotExist:
            return Response([], status=status.HTTP_200_OK)
    severity = request.query_params.get('severity')
    if severity:
        qs = qs.filter(severity=severity)
    vtype = request.query_params.get('type')
    if vtype:
        qs = qs.filter(vulnerability_type=vtype)
    run_id = request.query_params.get('sampling_run')
    if run_id:
        qs = qs.filter(sampling_run_id=run_id)
    return Response(PromptVulnerabilitySerializer(qs[:200], many=True).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def vulnerability_detail(request, pk):
    try:
        obj = PromptVulnerability.objects.select_related('brand', 'prompt', 'dimension', 'stage').get(pk=pk)
    except PromptVulnerability.DoesNotExist:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(PromptVulnerabilitySerializer(obj).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def vulnerability_analyze(request):
    sampling_run_id = request.data.get('sampling_run_id')
    brand_id = request.data.get('brand_id')
    if not sampling_run_id or not brand_id:
        return Response({'error': 'sampling_run_id and brand_id required'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        sampling_run = SamplingRun.objects.get(pk=sampling_run_id)
        brand = _resolve_brand(brand_id)
    except (SamplingRun.DoesNotExist, Brand.DoesNotExist) as e:
        return Response({'error': str(e)}, status=status.HTTP_404_NOT_FOUND)

    summary = VulnerabilityAnalysisService.analyze_run(sampling_run, brand)
    return Response(summary, status=status.HTTP_201_CREATED)


# ── Narrative endpoints ──────────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def narrative_list(request):
    qs = NarrativeSnapshot.objects.select_related('brand')
    brand_param = request.query_params.get('brand')
    if brand_param:
        try:
            brand = _resolve_brand(brand_param)
            qs = qs.filter(brand=brand)
        except Brand.DoesNotExist:
            return Response([], status=status.HTTP_200_OK)
    return Response(NarrativeSnapshotListSerializer(qs[:200], many=True).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def narrative_detail(request, pk):
    try:
        obj = NarrativeSnapshot.objects.select_related('brand').prefetch_related('shifts_to').get(pk=pk)
    except NarrativeSnapshot.DoesNotExist:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(NarrativeSnapshotSerializer(obj).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def narrative_timeline(request):
    brand_id = request.query_params.get('brand')
    if not brand_id:
        return Response({'error': 'brand query param required'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        brand = _resolve_brand(brand_id)
    except Brand.DoesNotExist:
        return Response({'error': 'Brand not found'}, status=status.HTTP_404_NOT_FOUND)
    days = int(request.query_params.get('days', 90))
    result = NarrativeTrackingService.get_narrative_timeline(brand, days=days)
    return Response({
        'snapshots': NarrativeSnapshotListSerializer(result['snapshots'], many=True).data,
        'shifts': [
            {'id': s.id, 'shift_type': s.shift_type, 'description': s.description,
             'magnitude': s.magnitude, 'direction': s.direction, 'details': s.details,
             'from_snapshot': s.from_snapshot_id, 'to_snapshot': s.to_snapshot_id}
            for s in result['shifts']
        ],
    })


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def narrative_snapshot_create(request):
    sampling_run_id = request.data.get('sampling_run_id')
    brand_id = request.data.get('brand_id')
    if not sampling_run_id or not brand_id:
        return Response({'error': 'sampling_run_id and brand_id required'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        sampling_run = SamplingRun.objects.get(pk=sampling_run_id)
        brand = _resolve_brand(brand_id)
    except (SamplingRun.DoesNotExist, Brand.DoesNotExist) as e:
        return Response({'error': str(e)}, status=status.HTTP_404_NOT_FOUND)

    snapshot = NarrativeTrackingService.create_snapshot(sampling_run, brand)
    shifts = NarrativeTrackingService.detect_shifts(brand, snapshot)

    # Generate alerts
    previous = NarrativeSnapshot.objects.filter(
        brand=brand, snapshot_date__lt=snapshot.snapshot_date
    ).first()
    AlertService.generate_alerts(sampling_run, brand, snapshot, previous)

    return Response(NarrativeSnapshotSerializer(snapshot).data, status=status.HTTP_201_CREATED)


# ── Alert endpoints ──────────────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def alert_list(request):
    qs = CompetitiveAlert.objects.select_related('brand')
    brand_param = request.query_params.get('brand')
    if brand_param:
        try:
            brand = _resolve_brand(brand_param)
            qs = qs.filter(brand=brand)
        except Brand.DoesNotExist:
            return Response([], status=status.HTTP_200_OK)
    severity = request.query_params.get('severity')
    if severity:
        qs = qs.filter(severity=severity)
    is_read = request.query_params.get('is_read')
    if is_read is not None:
        qs = qs.filter(is_read=is_read.lower() == 'true')
    return Response(CompetitiveAlertSerializer(qs[:200], many=True).data)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def alert_mark_read(request, pk):
    AlertService.mark_read(pk)
    return Response({'status': 'ok'})


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def alert_dismiss(request, pk):
    AlertService.dismiss(pk)
    return Response({'status': 'ok'})


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def alert_unread_count(request):
    brand_id = request.query_params.get('brand')
    if not brand_id:
        return Response({'error': 'brand query param required'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        brand = _resolve_brand(brand_id)
    except Brand.DoesNotExist:
        return Response({'count': 0})
    count = CompetitiveAlert.objects.filter(brand=brand, is_read=False, is_dismissed=False).count()
    return Response({'count': count})


# ── Competitor Trend endpoints ───────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def competitor_trend_list(request):
    """
    List competitor trends for a brand.
    Query params: brand (required), competitor (optional), limit (optional, default 100)
    """
    brand_id = request.query_params.get('brand')
    if not brand_id:
        return Response({'error': 'brand query param required'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        brand = _resolve_brand(brand_id)
    except Brand.DoesNotExist:
        return Response([], status=status.HTTP_200_OK)

    qs = CompetitorTrend.objects.filter(brand=brand).select_related('brand').order_by('-created_at')

    run_id = request.query_params.get('sampling_run')
    if run_id:
        qs = qs.filter(sampling_run_id=run_id)
    competitor = request.query_params.get('competitor')
    if competitor:
        qs = qs.filter(competitor_name__iexact=competitor)

    limit = int(request.query_params.get('limit', 100))
    return Response(CompetitorTrendSerializer(qs[:limit], many=True).data)


# ── Run Summary endpoints ───────────────────────────────────────────────

@api_view(['GET'])
@permission_classes([IsAuthenticated])
def run_summary_list(request):
    """
    List run summaries for a brand (time-series of overall performance).
    Query params: brand (required), limit (optional, default 50)
    """
    brand_id = request.query_params.get('brand')
    if not brand_id:
        return Response({'error': 'brand query param required'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        brand = _resolve_brand(brand_id)
    except Brand.DoesNotExist:
        return Response([], status=status.HTTP_200_OK)

    qs = RunSummary.objects.filter(brand=brand).select_related('brand').order_by('-created_at')
    run_id = request.query_params.get('sampling_run')
    if run_id:
        qs = qs.filter(sampling_run_id=run_id)
    limit = int(request.query_params.get('limit', 50))
    return Response(RunSummarySerializer(qs[:limit], many=True).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def run_summary_latest(request):
    """
    Get the latest run summary for a brand.
    Query params: brand (required)
    """
    brand_id = request.query_params.get('brand')
    if not brand_id:
        return Response({'error': 'brand query param required'}, status=status.HTTP_400_BAD_REQUEST)
    try:
        brand = _resolve_brand(brand_id)
    except Brand.DoesNotExist:
        return Response({'error': 'Brand not found'}, status=status.HTTP_404_NOT_FOUND)

    qs = RunSummary.objects.filter(brand=brand).select_related('brand').order_by('-created_at')
    run_id = request.query_params.get('sampling_run')
    if run_id:
        qs = qs.filter(sampling_run_id=run_id)
    summary = qs.first()
    if not summary:
        return Response({'error': 'No run summary available'}, status=status.HTTP_404_NOT_FOUND)
    return Response(RunSummarySerializer(summary).data)
