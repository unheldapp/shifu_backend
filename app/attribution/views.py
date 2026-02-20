from rest_framework import viewsets, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.conf import settings
from django.shortcuts import get_object_or_404

from app.accounts.mixins import OrgScopedQuerysetMixin
from .models import ContentAudit, ContentGap, ContentBrief, ContentGenerationTask
from .serializers import (
    ContentAuditListSerializer,
    ContentAuditDetailSerializer,
    ContentGapListSerializer,
    ContentGapDetailSerializer,
    ContentBriefSerializer,
    ContentGenerationTaskListSerializer,
    ContentGenerationTaskDetailSerializer,
)
from .services import ContentAuditService
from .content_generator import MultiAgentContentGenerator
from .tasks import run_content_audit
from app.sampling.models import SamplingRun
from app.brand.models import Brand
from app.action.models import ActionPlan


_PERMS = [IsAuthenticated]


class ContentAuditViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """Read-only viewset for content audits."""
    queryset = ContentAudit.objects.all()
    permission_classes = _PERMS
    org_filter_path = 'brand__organization'

    def get_serializer_class(self):
        if self.action == 'list':
            return ContentAuditListSerializer
        return ContentAuditDetailSerializer

    def get_queryset(self):
        qs = super().get_queryset()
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


class ContentGapViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """Read-only viewset for content gaps."""
    queryset = ContentGap.objects.all()
    permission_classes = _PERMS
    org_filter_path = 'content_audit__brand__organization'

    def get_serializer_class(self):
        if self.action == 'list':
            return ContentGapListSerializer
        return ContentGapDetailSerializer

    def get_queryset(self):
        qs = super().get_queryset()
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


class ContentBriefViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """Read-only viewset for content briefs."""
    queryset = ContentBrief.objects.all()
    serializer_class = ContentBriefSerializer
    permission_classes = _PERMS
    org_filter_path = 'content_audit__brand__organization'

    def get_queryset(self):
        qs = super().get_queryset()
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


# ── Content Generation endpoints ──────────────────────────────────────────────

class ContentGenerationTaskViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """Read-only viewset for content generation tasks."""
    queryset = ContentGenerationTask.objects.all()
    permission_classes = _PERMS
    org_filter_path = 'content_gap__content_audit__brand__organization'

    def get_serializer_class(self):
        if self.action == 'list':
            return ContentGenerationTaskListSerializer
        return ContentGenerationTaskDetailSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        gap_id = self.request.query_params.get('gap')
        if gap_id:
            qs = qs.filter(content_gap_id=gap_id)
        status_filter = self.request.query_params.get('status')
        if status_filter:
            qs = qs.filter(status=status_filter)
        return qs.select_related('content_gap', 'content_brief').prefetch_related(
            'research_artifacts', 'fact_checks'
        )


@api_view(['POST'])
@permission_classes(_PERMS)
def generate_content_for_gap(request, gap_id):
    """
    POST /api/attribution/gaps/{gap_id}/generate-content/
    Start multi-agent content generation for a content gap.

    Payload: {} (no parameters needed, uses gap and brief data)

    Returns: { task_id, status, message }
    """
    content_gap = get_object_or_404(ContentGap, id=gap_id)

    # Check if there's already a task in progress
    existing_task = ContentGenerationTask.objects.filter(
        content_gap=content_gap,
        status__in=['pending', 'researching', 'synthesizing', 'drafting', 'fact_checking'],
    ).first()

    if existing_task:
        return Response(
            {
                'error': f'Content generation already in progress for this gap (task: {existing_task.id})',
                'task_id': str(existing_task.id),
                'status': existing_task.status,
            },
            status=status.HTTP_409_CONFLICT,
        )

    # Get or create content brief
    content_brief = content_gap.briefs.first()
    if not content_brief:
        return Response(
            {'error': 'No content brief found for this gap. Create a brief first.'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    # Start generation (synchronous for now, can be made async with Celery later)
    try:
        generator = MultiAgentContentGenerator()
        task = generator.generate_content(content_gap_id=str(gap_id))

        serializer = ContentGenerationTaskDetailSerializer(task)
        return Response({
            'message': 'Content generation completed',
            'task': serializer.data,
        }, status=status.HTTP_201_CREATED)

    except Exception as e:
        return Response(
            {'error': f'Content generation failed: {str(e)}'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@api_view(['GET'])
@permission_classes(_PERMS)
def get_generation_task_status(request, task_id):
    """
    GET /api/attribution/generation-tasks/{task_id}/
    Get the status and results of a content generation task.
    """
    task = get_object_or_404(ContentGenerationTask, id=task_id)
    serializer = ContentGenerationTaskDetailSerializer(task)
    return Response(serializer.data)


@api_view(['POST'])
@permission_classes(_PERMS)
def approve_generated_content(request, task_id):
    """
    POST /api/attribution/generation-tasks/{task_id}/approve/
    Approve generated content for publication.

    Payload: {
        "reviewer_notes": "Optional feedback",
        "approved_by": "reviewer_name"
    }
    """
    task = get_object_or_404(ContentGenerationTask, id=task_id)

    if task.status not in ['ready_for_review', 'rejected']:
        return Response(
            {'error': f'Cannot approve task with status: {task.status}'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    from django.utils import timezone

    task.status = 'approved'
    task.reviewer_notes = request.data.get('reviewer_notes', '')
    task.approved_by = request.data.get('approved_by', '')
    task.approved_at = timezone.now()
    task.save()

    serializer = ContentGenerationTaskDetailSerializer(task)
    return Response({
        'message': 'Content approved successfully',
        'task': serializer.data,
    })


@api_view(['POST'])
@permission_classes(_PERMS)
def reject_generated_content(request, task_id):
    """
    POST /api/attribution/generation-tasks/{task_id}/reject/
    Reject generated content and provide feedback for improvement.

    Payload: {
        "reviewer_notes": "Reason for rejection (required)"
    }
    """
    task = get_object_or_404(ContentGenerationTask, id=task_id)

    if task.status not in ['ready_for_review', 'approved']:
        return Response(
            {'error': f'Cannot reject task with status: {task.status}'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    reviewer_notes = request.data.get('reviewer_notes', '').strip()
    if not reviewer_notes:
        return Response(
            {'error': 'reviewer_notes is required when rejecting content'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    task.status = 'rejected'
    task.reviewer_notes = reviewer_notes
    task.save()

    serializer = ContentGenerationTaskDetailSerializer(task)
    return Response({
        'message': 'Content rejected. Create a new generation task to regenerate.',
        'task': serializer.data,
    })
