from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import AllowAny
from django.conf import settings
from django.shortcuts import get_object_or_404
from django.utils import timezone

from .models import SamplingRun, SamplingPromptExecution
from .serializers import (
    SamplingRunListSerializer,
    SamplingRunDetailSerializer,
    SamplingRunCreateSerializer,
    SamplingPromptExecutionSerializer
)
from .services import SamplingService
from .tasks import execute_sampling_run


class SamplingRunViewSet(viewsets.ModelViewSet):
    """
    ViewSet for managing sampling runs.
    """
    queryset = SamplingRun.objects.all()
    permission_classes = [AllowAny] if settings.DEBUG else []
    
    def get_serializer_class(self):
        if self.action == 'list':
            return SamplingRunListSerializer
        elif self.action in ['create']:
            return SamplingRunCreateSerializer
        return SamplingRunDetailSerializer
    
    def get_queryset(self):
        """Filter by various parameters."""
        queryset = SamplingRun.objects.all()
        
        # Filter by decision space
        decision_space_id = self.request.query_params.get('decision_space', None)
        if decision_space_id:
            queryset = queryset.filter(decision_space_id=decision_space_id)
        
        # Filter by brand (via decision_space)
        brand_id = self.request.query_params.get('brand', None)
        if brand_id:
            queryset = queryset.filter(decision_space__brand__brand_id=brand_id)
        
        # Filter by status
        status_filter = self.request.query_params.get('status', None)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        
        # Filter by run type
        run_type = self.request.query_params.get('run_type', None)
        if run_type:
            queryset = queryset.filter(run_type=run_type)
        
        return queryset.select_related(
            'decision_space', 'decision_space__brand', 'created_by'
        ).prefetch_related('executions', 'executions__prompt')
    
    @action(detail=True, methods=['post'])
    def execute(self, request, pk=None):
        """
        Execute (or resume) a sampling run in a background thread.
        This will process all pending/running prompt executions.
        Can resume a run that was interrupted (e.g., server restart).
        """
        run = self.get_object()
        
        if run.status not in ['pending', 'running']:
            return Response(
                {'error': f'Cannot execute run in status: {run.status}'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        try:
            execute_sampling_run.delay(run.id)
            serializer = self.get_serializer(run)
            return Response(serializer.data)
        except Exception as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'])
    def statistics(self, request, pk=None):
        """Get detailed statistics for a sampling run."""
        run = self.get_object()
        service = SamplingService()
        stats = service.get_run_statistics(run)
        return Response(stats)
    
    @action(detail=True, methods=['get'])
    def executions(self, request, pk=None):
        """Get all executions for a sampling run."""
        run = self.get_object()
        executions = run.executions.all().select_related('prompt', 'prompt__dimension', 'prompt__dimension__stage')
        
        # Filter by status if provided
        status_filter = request.query_params.get('status', None)
        if status_filter:
            executions = executions.filter(status=status_filter)
        
        # Filter by tier if provided
        tier_filter = request.query_params.get('tier', None)
        if tier_filter:
            executions = executions.filter(tier=tier_filter)
        
        serializer = SamplingPromptExecutionSerializer(executions, many=True)
        return Response(serializer.data)
    
    @action(detail=True, methods=['post'])
    def cancel(self, request, pk=None):
        """Cancel a running or pending sampling run."""
        run = self.get_object()
        
        if run.status not in ['pending', 'running']:
            return Response(
                {'error': f'Cannot cancel run in status: {run.status}'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        run.status = 'cancelled'
        run.completed_at = timezone.now()
        run.save()
        
        serializer = self.get_serializer(run)
        return Response(serializer.data)
    
    @action(detail=False, methods=['post'], url_path='create-and-execute')
    def create_and_execute(self, request):
        """
        Create a new sampling run and execute it immediately.
        POST /api/sampling/runs/create-and-execute/
        Body: {
            "decision_space_id": 123,
            "run_scope": "canonical_only",  # or "exploratory", "stress", "full"
            "run_type": "manual"
        }
        """
        from app.decisionspace.models import DecisionSpace
        
        decision_space_id = request.data.get('decision_space_id')
        if not decision_space_id:
            return Response(
                {'error': 'decision_space_id is required'},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        decision_space = get_object_or_404(DecisionSpace, id=decision_space_id)
        run_scope = request.data.get('run_scope', 'canonical_only')
        run_type = request.data.get('run_type', 'manual')
        
        reuse_recent = request.data.get('reuse_recent', True)

        try:
            service = SamplingService()
            run = service.create_sampling_run(
                decision_space=decision_space,
                run_type=run_type,
                run_scope=run_scope,
                reuse_recent=reuse_recent,
                metadata={'created_via': 'api', 'run_scope': run_scope},
            )

            # Dispatch execution to Celery worker
            execute_sampling_run.delay(run.id)

            serializer = self.get_serializer(run)
            return Response(serializer.data, status=status.HTTP_201_CREATED)
        except Exception as e:
            return Response(
                {'error': str(e)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )
    
    @action(detail=True, methods=['get'], url_path='progress')
    def progress(self, request, pk=None):
        """
        Get detailed progress information for a sampling run.
        Returns execution status breakdown and progress percentage.
        """
        run = self.get_object()
        
        executions = run.executions.all()
        total = executions.count()
        completed = executions.filter(status='completed').count()
        failed = executions.filter(status='failed').count()
        running = executions.filter(status='running').count()
        pending = executions.filter(status='pending').count()
        
        progress_pct = (completed / total * 100) if total > 0 else 0
        
        reused = executions.filter(
            execution_context__has_key='reused_from',
        ).count()

        return Response({
            'run_id': str(run.id),
            'status': run.status,
            'run_scope': run.run_scope,
            'total': total,
            'completed': completed,
            'failed': failed,
            'running': running,
            'pending': pending,
            'reused': reused,
            'progress_percent': round(progress_pct, 1),
            'success_rate': run.success_rate,
            'total_tokens': run.total_tokens,
            'estimated_cost': float(run.estimated_cost),
            'started_at': run.started_at.isoformat() if run.started_at else None,
            'completed_at': run.completed_at.isoformat() if run.completed_at else None,
        })


class SamplingPromptExecutionViewSet(viewsets.ReadOnlyModelViewSet):
    """
    Read-only ViewSet for viewing prompt executions.
    """
    queryset = SamplingPromptExecution.objects.all()
    serializer_class = SamplingPromptExecutionSerializer
    permission_classes = [AllowAny] if settings.DEBUG else []
    
    def get_queryset(self):
        """Filter by various parameters."""
        queryset = SamplingPromptExecution.objects.all()
        
        # Filter by sampling run
        run_id = self.request.query_params.get('sampling_run', None)
        if run_id:
            queryset = queryset.filter(sampling_run_id=run_id)
        
        # Filter by prompt
        prompt_id = self.request.query_params.get('prompt', None)
        if prompt_id:
            queryset = queryset.filter(prompt_id=prompt_id)
        
        # Filter by status
        status_filter = self.request.query_params.get('status', None)
        if status_filter:
            queryset = queryset.filter(status=status_filter)
        
        # Filter by tier
        tier_filter = self.request.query_params.get('tier', None)
        if tier_filter:
            queryset = queryset.filter(tier=tier_filter)
        
        return queryset.select_related(
            'sampling_run', 'prompt', 'prompt__dimension', 'prompt__dimension__stage'
        )

