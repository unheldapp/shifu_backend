from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticatedOrReadOnly, AllowAny
from django.conf import settings
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods

from .models import (
    DecisionSpace, DecisionStage, DecisionDimension,
    DecisionPrompt, CompetitorContext
)
from .serializers import (
    DecisionSpaceListSerializer, DecisionSpaceDetailSerializer,
    DecisionSpaceCreateSerializer, DecisionStageSerializer,
    DecisionStageCreateSerializer, DecisionDimensionSerializer,
    DecisionDimensionCreateSerializer, DecisionPromptSerializer,
    DecisionPromptCreateSerializer, CompetitorContextSerializer,
    AuditLogSerializer
)
from app.common.models import AuditLog
from .services import DecisionSpaceExportService, OpenAIService


class DecisionSpaceViewSet(viewsets.ModelViewSet):
    """
    ViewSet for Decision Space CRUD operations.
    """
    queryset = DecisionSpace.objects.all()
    # Allow unauthenticated access in development, require auth in production
    permission_classes = [AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly]
    
    def get_serializer_class(self):
        if self.action == 'list':
            return DecisionSpaceListSerializer
        elif self.action in ['create', 'update', 'partial_update']:
            return DecisionSpaceCreateSerializer
        return DecisionSpaceDetailSerializer
    
    def get_queryset(self):
        """Filter by brand_id or brand if provided."""
        queryset = DecisionSpace.objects.all()
        brand_id = self.request.query_params.get('brand_id', None)
        brand = self.request.query_params.get('brand', None)
        is_active = self.request.query_params.get('is_active', None)
        
        if brand_id:
            queryset = queryset.filter(brand__brand_id=brand_id)
        elif brand:
            queryset = queryset.filter(brand_id=brand)
        
        target_market = self.request.query_params.get('target_market', None)
        if target_market:
            queryset = queryset.filter(target_market=target_market)
        
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() == 'true')
        
        return queryset.select_related('brand', 'created_by', 'parent_version').prefetch_related(
            'stages__dimensions__prompts', 'competitors'
        )
    
    @action(detail=True, methods=['post'])
    def create_version(self, request, pk=None):
        """
        Create a new version of the decision space.
        Copies all related data and increments version number.
        """
        decision_space = self.get_object()
        
        with transaction.atomic():
            new_version = decision_space.create_new_version(user=request.user)
            
            # Log version creation
            AuditLog.log_change(
                instance=new_version,
                change_type='versioned',
                change_description=f"New version {new_version.version} created from version {decision_space.version}",
                changed_by=request.user if request.user.is_authenticated else None
            )
        
        serializer = DecisionSpaceDetailSerializer(new_version)
        return Response(serializer.data, status=status.HTTP_201_CREATED)
    
    @action(detail=True, methods=['post'])
    def activate(self, request, pk=None):
        """Activate this version and deactivate others for the same brand."""
        decision_space = self.get_object()
        
        with transaction.atomic():
            # Deactivate all other versions for this brand
            DecisionSpace.objects.filter(
                brand=decision_space.brand
            ).exclude(id=decision_space.id).update(is_active=False)
            
            # Activate this version
            decision_space.is_active = True
            decision_space.save()
            
            # Log activation
            AuditLog.log_change(
                instance=decision_space,
                change_type='updated',
                change_description=f"Version {decision_space.version} activated",
                changed_by=request.user if request.user.is_authenticated else None
            )
        
        serializer = DecisionSpaceDetailSerializer(decision_space)
        return Response(serializer.data)
    
    @action(detail=True, methods=['get'])
    def export(self, request, pk=None):
        """Export decision space as machine-readable JSON."""
        decision_space = self.get_object()
        export_service = DecisionSpaceExportService()
        export_data = export_service.export_decision_space(decision_space)
        return Response(export_data)
    
    @action(detail=True, methods=['get'])
    def versions(self, request, pk=None):
        """Get all versions of this decision space."""
        decision_space = self.get_object()
        versions = DecisionSpace.objects.filter(
            brand=decision_space.brand
        ).order_by('-version')
        serializer = DecisionSpaceListSerializer(versions, many=True)
        return Response(serializer.data)


class DecisionStageViewSet(viewsets.ModelViewSet):
    """ViewSet for Decision Stage operations."""
    queryset = DecisionStage.objects.all()
    serializer_class = DecisionStageSerializer
    permission_classes = [AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly]
    
    def get_queryset(self):
        """Filter by decision_space if provided."""
        queryset = DecisionStage.objects.all()
        decision_space_id = self.request.query_params.get('decision_space', None)
        
        if decision_space_id:
            queryset = queryset.filter(decision_space_id=decision_space_id)
        
        return queryset.select_related('decision_space').prefetch_related(
            'dimensions__prompts'
        )
    
    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return DecisionStageCreateSerializer
        return DecisionStageSerializer
    
    def perform_create(self, serializer):
        """Create stage and log the action."""
        stage = serializer.save()
        
        AuditLog.log_change(
            instance=stage.decision_space,
            change_type='field_added',
            change_description=f"Stage '{stage.name}' added",
            changed_by=self.request.user if self.request.user.is_authenticated else None,
            new_data={'stage_id': stage.id, 'name': stage.name, 'order': stage.order}
        )
    
    def perform_destroy(self, instance):
        """Delete stage and log the action."""
        decision_space = instance.decision_space
        stage_data = {
            'stage_id': instance.id,
            'name': instance.name,
            'order': instance.order
        }
        
        instance.delete()
        
        AuditLog.log_change(
            instance=decision_space,
            change_type='field_removed',
            change_description=f"Stage '{stage_data['name']}' removed",
            changed_by=self.request.user if self.request.user.is_authenticated else None,
            old_data=stage_data
        )


class DecisionDimensionViewSet(viewsets.ModelViewSet):
    """ViewSet for Decision Dimension operations."""
    queryset = DecisionDimension.objects.all()
    serializer_class = DecisionDimensionSerializer
    permission_classes = [AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly]
    
    def get_queryset(self):
        """Filter by stage if provided."""
        queryset = DecisionDimension.objects.all()
        stage_id = self.request.query_params.get('stage', None)
        
        if stage_id:
            queryset = queryset.filter(stage_id=stage_id)
        
        return queryset.select_related('stage__decision_space').prefetch_related('prompts')
    
    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return DecisionDimensionCreateSerializer
        return DecisionDimensionSerializer
    
    def perform_create(self, serializer):
        """Create dimension and log the action."""
        dimension = serializer.save()
        
        AuditLog.log_change(
            instance=dimension.stage.decision_space,
            change_type='field_added',
            change_description=f"Dimension '{dimension.name}' added to stage '{dimension.stage.name}'",
            changed_by=self.request.user if self.request.user.is_authenticated else None,
            new_data={
                'dimension_id': dimension.id,
                'name': dimension.name,
                'weight': str(dimension.weight),
                'stage': dimension.stage.name
            }
        )
    
    def perform_update(self, serializer):
        """Update dimension and log weight changes."""
        old_weight = self.get_object().weight
        dimension = serializer.save()
        new_weight = dimension.weight
        
        change_type = 'dimension_updated'
        if old_weight != new_weight:
            change_type = 'weight_changed'
        
        AuditLog.log_change(
            instance=dimension.stage.decision_space,
            change_type='field_updated',
            change_description=f"Dimension '{dimension.name}' updated",
            changed_by=self.request.user if self.request.user.is_authenticated else None,
            old_data={'weight': str(old_weight)},
            new_data={'weight': str(new_weight)},
            metadata={'change_type': change_type}
        )
    
    def perform_destroy(self, instance):
        """Delete dimension and log the action."""
        decision_space = instance.stage.decision_space
        dimension_data = {
            'dimension_id': instance.id,
            'name': instance.name,
            'weight': str(instance.weight),
            'stage': instance.stage.name
        }
        
        instance.delete()
        
        AuditLog.log_change(
            instance=decision_space,
            change_type='field_removed',
            change_description=f"Dimension '{dimension_data['name']}' removed",
            changed_by=self.request.user if self.request.user.is_authenticated else None,
            old_data=dimension_data
        )


class DecisionPromptViewSet(viewsets.ModelViewSet):
    """ViewSet for Decision Prompt operations."""
    queryset = DecisionPrompt.objects.all()
    serializer_class = DecisionPromptSerializer
    permission_classes = [AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly]
    
    def get_queryset(self):
        """Filter by dimension if provided."""
        queryset = DecisionPrompt.objects.all()
        dimension_id = self.request.query_params.get('dimension', None)
        
        if dimension_id:
            queryset = queryset.filter(dimension_id=dimension_id)
        
        return queryset.select_related('dimension__stage__decision_space')
    
    def get_serializer_class(self):
        if self.action in ['create', 'update', 'partial_update']:
            return DecisionPromptCreateSerializer
        return DecisionPromptSerializer
    
    def perform_create(self, serializer):
        """Create prompt and log the action."""
        prompt = serializer.save()
        
        AuditLog.log_change(
            instance=prompt.dimension.stage.decision_space,
            change_type='field_added',
            change_description=f"Prompt added to dimension '{prompt.dimension.name}'",
            changed_by=self.request.user if self.request.user.is_authenticated else None,
            new_data={
                'prompt_id': prompt.id,
                'text': prompt.text[:100],
                'dimension': prompt.dimension.name
            }
        )
    
    def perform_destroy(self, instance):
        """Delete prompt and log the action."""
        decision_space = instance.dimension.stage.decision_space
        prompt_data = {
            'prompt_id': instance.id,
            'text': instance.text[:100],
            'dimension': instance.dimension.name
        }
        
        instance.delete()
        
        AuditLog.log_change(
            instance=decision_space,
            change_type='field_removed',
            change_description=f"Prompt removed from dimension '{prompt_data['dimension']}'",
            changed_by=self.request.user if self.request.user.is_authenticated else None,
            old_data=prompt_data
        )


class CompetitorContextViewSet(viewsets.ModelViewSet):
    """ViewSet for Competitor Context operations."""
    queryset = CompetitorContext.objects.all()
    serializer_class = CompetitorContextSerializer
    permission_classes = [AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly]
    
    def get_queryset(self):
        """Filter by decision_space if provided."""
        queryset = CompetitorContext.objects.all()
        decision_space_id = self.request.query_params.get('decision_space', None)
        
        if decision_space_id:
            queryset = queryset.filter(decision_space_id=decision_space_id)
        
        return queryset.select_related('decision_space')


@require_http_methods(["GET"])
def health_check(request):
    """Health check endpoint for decisionspace service."""
    return JsonResponse({
        'service': 'decisionspace',
        'status': 'healthy',
        'message': 'Decision Space service is running'
    })
