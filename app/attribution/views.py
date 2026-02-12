from rest_framework import viewsets, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import AllowAny, IsAuthenticatedOrReadOnly
from django.conf import settings
from django.shortcuts import get_object_or_404

from .models import ContentAudit, ContentGap, ContentBrief
from .serializers import (
    ContentAuditListSerializer,
    ContentAuditDetailSerializer,
    ContentGapListSerializer,
    ContentGapDetailSerializer,
    ContentBriefSerializer,
)
from .services import ContentAuditService
from .tasks import run_content_audit
from app.sampling.models import SamplingRun
from app.brand.models import Brand
from app.action.models import ActionPlan


_PERMS = [AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly]


class ContentAuditViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only viewset for content audits."""
    queryset = ContentAudit.objects.all()
    permission_classes = _PERMS

    def get_serializer_class(self):
        if self.action == 'list':
            return ContentAuditListSerializer
        return ContentAuditDetailSerializer

    def get_queryset(self):
        qs = ContentAudit.objects.all()
        brand_id = self.request.query_params.get('brand')
        if brand_id:
            qs = qs.filter(brand__brand_id=brand_id)
        run_id = self.request.query_params.get('sampling_run')
        if run_id:
            qs = qs.filter(sampling_run_id=run_id)
        status_filter = self.request.query_params.get('status')
        if status_filter:
            qs = qs.filter(status=status_filter)
        return qs.select_related('brand', 'sampling_run').prefetch_related('gaps')


class ContentGapViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only viewset for content gaps."""
    queryset = ContentGap.objects.all()
    permission_classes = _PERMS

    def get_serializer_class(self):
        if self.action == 'list':
            return ContentGapListSerializer
        return ContentGapDetailSerializer

    def get_queryset(self):
        qs = ContentGap.objects.all()
        audit_id = self.request.query_params.get('audit')
        if audit_id:
            qs = qs.filter(content_audit_id=audit_id)
        severity = self.request.query_params.get('severity')
        if severity:
            qs = qs.filter(severity=severity)
        gap_type = self.request.query_params.get('gap_type')
        if gap_type:
            qs = qs.filter(gap_type=gap_type)
        return qs.select_related('content_audit').prefetch_related('briefs')


class ContentBriefViewSet(viewsets.ReadOnlyModelViewSet):
    """Read-only viewset for content briefs."""
    queryset = ContentBrief.objects.all()
    serializer_class = ContentBriefSerializer
    permission_classes = _PERMS

    def get_queryset(self):
        qs = ContentBrief.objects.all()
        audit_id = self.request.query_params.get('audit')
        if audit_id:
            qs = qs.filter(content_audit_id=audit_id)
        gap_id = self.request.query_params.get('gap')
        if gap_id:
            qs = qs.filter(content_gap_id=gap_id)
        return qs.select_related('content_gap', 'content_audit')


# ── Custom endpoints ──────────────────────────────────────────────────

@api_view(['POST'])
@permission_classes(_PERMS)
def trigger_content_audit(request, run_id):
    """
    POST /api/attribution/runs/{run_id}/audit/
    Trigger a content audit for a sampling run.
    Can be run synchronously (default) or asynchronously via Celery.
    """
    sampling_run = get_object_or_404(SamplingRun, id=run_id)

    if sampling_run.status not in ['completed', 'partial']:
        return Response(
            {'error': f'Cannot audit run with status: {sampling_run.status}'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    brand_id = request.data.get('brand_id')
    brand = get_object_or_404(Brand, brand_id=brand_id) if brand_id else sampling_run.decision_space.brand

    if not brand:
        return Response(
            {'error': 'No brand specified and decision space has no brand.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    # Find associated action plan
    action_plan = ActionPlan.objects.filter(
        sampling_run=sampling_run, brand=brand,
    ).first()

    async_mode = request.data.get('async', False)

    if async_mode:
        # Queue as Celery task
        task = run_content_audit.delay(
            str(sampling_run.id),
            str(brand.brand_id),
            str(action_plan.id) if action_plan else None,
        )
        return Response({
            'message': 'Content audit queued',
            'task_id': task.id,
        }, status=status.HTTP_202_ACCEPTED)
    else:
        # Run synchronously
        try:
            service = ContentAuditService()
            audit = service.run_audit(
                sampling_run=sampling_run,
                brand=brand,
                action_plan=action_plan,
                verbose=request.data.get('verbose', False),
            )
            serializer = ContentAuditDetailSerializer(audit)
            return Response({
                'message': f'Content audit completed for {brand.name}',
                'audit': serializer.data,
            })
        except Exception as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )


@api_view(['GET'])
@permission_classes(_PERMS)
def get_brand_content_audit(request, brand_id):
    """
    GET /api/attribution/brands/{brand_id}/audit/
    Get the latest content audit for a brand.
    """
    brand = get_object_or_404(Brand, brand_id=brand_id)
    audit = ContentAudit.objects.filter(
        brand=brand, status='completed',
    ).order_by('-created_at').first()

    if not audit:
        return Response(
            {'message': 'No content audit found for this brand.'},
            status=status.HTTP_404_NOT_FOUND,
        )

    serializer = ContentAuditDetailSerializer(audit)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes(_PERMS)
def get_run_content_audit(request, run_id):
    """
    GET /api/attribution/runs/{run_id}/audit/
    Get the content audit for a specific sampling run.
    """
    sampling_run = get_object_or_404(SamplingRun, id=run_id)
    audit = ContentAudit.objects.filter(
        sampling_run=sampling_run, status='completed',
    ).first()

    if not audit:
        return Response(
            {'message': 'No content audit found for this run.'},
            status=status.HTTP_404_NOT_FOUND,
        )

    serializer = ContentAuditDetailSerializer(audit)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes(_PERMS)
def get_gap_detail(request, gap_id):
    """
    GET /api/attribution/gaps/{gap_id}/
    Get full detail of a content gap including briefs.
    """
    gap = get_object_or_404(ContentGap, id=gap_id)
    serializer = ContentGapDetailSerializer(gap)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes(_PERMS)
def get_signal_attribution(request, signal_id):
    """
    GET /api/attribution/signals/{signal_id}/
    Get the attribution data for a specific decision signal.
    Returns the "why AI says this" data from Layer 1.
    """
    from app.framing.models import DecisionSignal

    signal = get_object_or_404(DecisionSignal, id=signal_id)

    return Response({
        'signal_id': str(signal.id),
        'brand_mentioned': signal.brand_mentioned,
        'brand_role': signal.brand_role,
        'framing': signal.framing,
        'attribution_reason': signal.attribution_reason,
        'attribution_factors': signal.attribution_factors,
        'source_indicators': signal.source_indicators,
        'evidence_spans': signal.evidence_spans,
        'confidence_score': float(signal.confidence_score),
        'classification_tier': signal.classification_tier,
        'classification_model': signal.classification_model,
    })
