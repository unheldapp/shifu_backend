from rest_framework import viewsets, status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.conf import settings
from django.shortcuts import get_object_or_404

from app.accounts.mixins import OrgScopedQuerysetMixin
from .models import ActionPlan, ActionRecommendation, ActionEvidence
from .serializers import (
    ActionPlanListSerializer,
    ActionPlanDetailSerializer,
    ActionRecommendationListSerializer,
    ActionRecommendationDetailSerializer,
    ActionEvidenceSerializer,
)
from .services import ActionEngineService
from app.sampling.models import SamplingRun
from app.brand.models import Brand


_PERMS = [IsAuthenticated]


class ActionPlanViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """Read-only viewset for action plans."""
    queryset = ActionPlan.objects.all()
    permission_classes = _PERMS
    org_filter_path = 'brand__organization'

    def get_serializer_class(self):
        if self.action == 'list':
            return ActionPlanListSerializer
        return ActionPlanDetailSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        brand_id = self.request.query_params.get('brand')
        if brand_id:
            qs = qs.filter(brand__brand_id=brand_id)
        run_id = self.request.query_params.get('sampling_run')
        if run_id:
            qs = qs.filter(sampling_run_id=run_id)
        return qs.select_related('brand', 'sampling_run', 'decision_space').prefetch_related('actions')


class ActionRecommendationViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """Read-only viewset for individual actions."""
    queryset = ActionRecommendation.objects.all()
    permission_classes = _PERMS
    org_filter_path = 'action_plan__brand__organization'

    def get_serializer_class(self):
        if self.action == 'list':
            return ActionRecommendationListSerializer
        return ActionRecommendationDetailSerializer

    def get_queryset(self):
        qs = super().get_queryset()
        plan_id = self.request.query_params.get('plan')
        if plan_id:
            qs = qs.filter(action_plan_id=plan_id)
        urgency = self.request.query_params.get('urgency')
        if urgency:
            qs = qs.filter(urgency=urgency)
        action_type = self.request.query_params.get('action_type')
        if action_type:
            qs = qs.filter(action_type=action_type)
        status_filter = self.request.query_params.get('status')
        if status_filter:
            qs = qs.filter(status=status_filter)
        return qs.select_related('action_plan').prefetch_related('evidence')


# ── Custom endpoints ──────────────────────────────────────────────────

@api_view(['POST'])
@permission_classes(_PERMS)
def generate_action_plan(request, run_id):
    """
    POST /api/action/runs/{run_id}/generate/
    Trigger action plan generation for a sampling run.
    """
    sampling_run = get_object_or_404(SamplingRun, id=run_id)

    if sampling_run.status not in ['completed', 'partial']:
        return Response(
            {'error': f'Cannot generate actions for run with status: {sampling_run.status}'},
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
        service = ActionEngineService()
        summary = service.generate_action_plan(sampling_run, brand, verbose=verbose)
        return Response({
            'message': f'Action plan generated for run {run_id}',
            'summary': summary,
        })
    except Exception as e:
        return Response(
            {'error': str(e)},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR,
        )


@api_view(['GET'])
@permission_classes(_PERMS)
def get_brand_action_plan(request, brand_id):
    """
    GET /api/action/brands/{brand_id}/plan/
    Get the action plan for a brand. Filters by sampling_run if provided,
    otherwise returns the latest plan.
    """
    brand = get_object_or_404(Brand, brand_id=brand_id)
    plans = ActionPlan.objects.filter(brand=brand)
    run_id = request.query_params.get('sampling_run')
    if run_id:
        plans = plans.filter(sampling_run_id=run_id)
    plan = plans.order_by('-created_at').first()
    if not plan:
        return Response(
            {'message': 'No action plan found for this brand.'},
            status=status.HTTP_404_NOT_FOUND,
        )
    serializer = ActionPlanDetailSerializer(plan)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes(_PERMS)
def get_run_action_plan(request, run_id):
    """
    GET /api/action/runs/{run_id}/plan/
    Get the action plan for a specific sampling run.
    """
    sampling_run = get_object_or_404(SamplingRun, id=run_id)
    plan = ActionPlan.objects.filter(sampling_run=sampling_run).first()
    if not plan:
        return Response(
            {'message': 'No action plan found for this run.'},
            status=status.HTTP_404_NOT_FOUND,
        )
    serializer = ActionPlanDetailSerializer(plan)
    return Response(serializer.data)


@api_view(['GET'])
@permission_classes(_PERMS)
def get_action_detail(request, action_id):
    """
    GET /api/action/actions/{action_id}/
    Get full details of a single action recommendation including evidence.
    """
    action = get_object_or_404(ActionRecommendation, id=action_id)
    serializer = ActionRecommendationDetailSerializer(action)
    return Response(serializer.data)


@api_view(['PATCH'])
@permission_classes(_PERMS)
def update_action_status(request, action_id):
    """
    PATCH /api/action/actions/{action_id}/status/
    Update the workflow status of an action.
    Body: {"status": "acknowledged|in_progress|completed|dismissed"}
    """
    action = get_object_or_404(ActionRecommendation, id=action_id)
    new_status = request.data.get('status')

    valid_statuses = [c[0] for c in ActionRecommendation.STATUS_CHOICES]
    if new_status not in valid_statuses:
        return Response(
            {'error': f'Invalid status. Valid values: {valid_statuses}'},
            status=status.HTTP_400_BAD_REQUEST,
        )

    action.status = new_status
    action.save(update_fields=['status', 'updated_at'])

    return Response({
        'id': str(action.id),
        'status': action.status,
        'title': action.title,
    })

