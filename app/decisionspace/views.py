import csv
import io

from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.parsers import MultiPartParser, FormParser, JSONParser
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.conf import settings

from app.accounts.mixins import OrgScopedQuerysetMixin
from django.shortcuts import get_object_or_404
from django.db import transaction
from django.http import HttpResponse, JsonResponse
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


class DecisionSpaceViewSet(OrgScopedQuerysetMixin, viewsets.ModelViewSet):
    """
    ViewSet for Decision Space CRUD operations.
    """
    queryset = DecisionSpace.objects.all()
    permission_classes = [IsAuthenticated]
    org_filter_path = 'brand__organization'
    
    def get_serializer_class(self):
        if self.action == 'list':
            return DecisionSpaceListSerializer
        elif self.action in ['create', 'update', 'partial_update']:
            return DecisionSpaceCreateSerializer
        return DecisionSpaceDetailSerializer
    
    def get_queryset(self):
        """Filter by brand_id or brand if provided."""
        queryset = super().get_queryset()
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
    
    def perform_create(self, serializer):
        """Create the space and optionally seed default stages & dimensions."""
        space = serializer.save()
        if self.request.data.get('create_defaults'):
            self._seed_default_stages(space)

    @staticmethod
    def _seed_default_stages(space):
        """Create the 5 default buyer-journey stages with dimensions (no prompts)."""
        from .models import DecisionStage, DecisionDimension
        cat = space.specific_category or space.brand.specific_category or space.brand.get_industry_display()
        stages = [
            ('Awareness', 1, 'How buyers first discover the category', [
                ('Category awareness', 0.35, f'Awareness of {cat} solutions'),
                ('Brand visibility', 0.35, 'How visible the brand is in search/recommendations'),
                ('Information quality', 0.30, 'Quality and accessibility of educational content'),
            ]),
            ('Consideration', 2, 'Active evaluation of options', [
                ('Product capability', 0.30, 'Core product features and capabilities'),
                ('Ease of use', 0.25, 'User-friendliness and learning curve'),
                ('Pricing perception', 0.25, 'Perceived value for money'),
                ('Reviews and social proof', 0.20, 'Peer opinions and third-party validation'),
            ]),
            ('Comparison', 3, 'Side-by-side evaluation against alternatives', [
                ('Competitive positioning', 0.30, 'How the brand stacks up against competitors'),
                ('Feature differentiation', 0.25, 'Unique features vs alternatives'),
                ('Accuracy and reliability', 0.25, 'Technical reliability and accuracy'),
                ('Value comparison', 0.20, 'Price-to-value ratio vs competitors'),
            ]),
            ('Trust / Risk', 4, 'Building confidence and addressing concerns', [
                ('Safety and certification', 0.30, 'Regulatory compliance and safety standards'),
                ('Brand credibility', 0.25, 'Trust signals, endorsements, credentials'),
                ('Customer support', 0.25, 'Post-purchase support and reliability'),
                ('Risk mitigation', 0.20, 'Return policies, warranties, guarantees'),
            ]),
            ('Conversion / Choice', 5, 'Final purchase decision', [
                ('Purchase friction', 0.30, 'Ease of the purchase/signup process'),
                ('Final recommendation', 0.25, 'Final AI recommendation strength'),
                ('Offer competitiveness', 0.25, 'Promotion and deal attractiveness'),
                ('Decision confidence', 0.20, 'How confident the buyer feels'),
            ]),
        ]
        for stage_name, order, desc, dims in stages:
            stage = DecisionStage.objects.create(
                decision_space=space, name=stage_name, order=order, description=desc,
            )
            for dim_name, weight, dim_desc in dims:
                DecisionDimension.objects.create(
                    stage=stage, name=dim_name, weight=weight, description=dim_desc,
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
    
    @action(detail=True, methods=['post'])
    def regenerate_prompts(self, request, pk=None):
        """
        Delete existing prompts and regenerate them for this decision space.
        Runs in a background thread so the response returns immediately.
        """
        import threading
        decision_space = self.get_object()
        brand = decision_space.brand

        if brand.enrichment_status == 'running':
            return Response(
                {'error': 'Enrichment is already running for this brand.'},
                status=status.HTTP_409_CONFLICT,
            )

        # Delete existing prompts
        from .models import DecisionPrompt
        deleted_count = DecisionPrompt.objects.filter(
            dimension__stage__decision_space=decision_space
        ).delete()[0]

        # Mark as running
        brand.enrichment_status = 'running'
        brand.save(update_fields=['enrichment_status'])

        def _regenerate(space_id, brand_pk):
            import django
            django.setup()
            from app.brand.models import Brand as BrandModel
            from app.brand.services import BrandEnrichmentService
            from app.decisionspace.models import DecisionSpace as DSModel, DecisionDimension

            try:
                brand_obj = BrandModel.objects.get(pk=brand_pk)
                space_obj = DSModel.objects.get(pk=space_id)
                service = BrandEnrichmentService()

                # Gather research + competitors the same way enrichment does
                research = brand_obj.ai_enrichment or {}
                competitors = brand_obj.known_competitors or []
                competitor_dicts = [{'name': c} for c in competitors] if isinstance(competitors, list) and competitors and isinstance(competitors[0], str) else competitors

                dimensions = list(
                    DecisionDimension.objects.filter(
                        stage__decision_space=space_obj
                    ).select_related('stage')
                )

                # Generate prompt strategy first
                strategy = service._generate_prompt_strategy(
                    brand_obj, research, competitor_dicts, dimensions
                )
                meta = space_obj.metadata or {}
                meta['prompt_strategy'] = strategy
                space_obj.metadata = meta
                space_obj.save(update_fields=['metadata'])

                service._generate_all_prompts(
                    space=space_obj,
                    brand=brand_obj,
                    research=research,
                    competitors=competitor_dicts,
                    dimensions=dimensions,
                )

                brand_obj.enrichment_status = 'completed'
                brand_obj.save(update_fields=['enrichment_status'])
            except Exception as exc:
                import logging
                logging.getLogger(__name__).exception(
                    "Prompt regeneration failed for space %s: %s", space_id, exc
                )
                try:
                    brand_obj = BrandModel.objects.get(pk=brand_pk)
                    brand_obj.enrichment_status = 'failed'
                    brand_obj.save(update_fields=['enrichment_status'])
                except Exception:
                    pass

        thread = threading.Thread(
            target=_regenerate,
            args=(decision_space.pk, brand.pk),
            daemon=True,
        )
        thread.start()

        return Response({
            'message': f'Regenerating prompts for {brand.name}. Deleted {deleted_count} old prompts.',
            'deleted_count': deleted_count,
            'status': 'running',
        })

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

    @action(detail=True, methods=['get'], url_path='export-prompts-csv')
    def export_prompts_csv(self, request, pk=None):
        """Export all prompts as CSV."""
        space = self.get_object()
        response = HttpResponse(content_type='text/csv')
        response['Content-Disposition'] = f'attachment; filename="{space.brand.brand_id}_prompts.csv"'

        writer = csv.writer(response)
        writer.writerow(['stage', 'dimension', 'text', 'prompt_type', 'prompt_set_role', 'source', 'intent_type'])

        for stage in space.stages.all().order_by('order'):
            for dim in stage.dimensions.all().order_by('-weight'):
                for p in dim.prompts.all().order_by('prompt_set_role', 'prompt_type'):
                    writer.writerow([stage.name, dim.name, p.text, p.prompt_type, p.prompt_set_role, p.source, p.intent_type])

        return response

    @action(detail=True, methods=['post'], url_path='import-prompts-csv', parser_classes=[MultiPartParser, FormParser])
    def import_prompts_csv(self, request, pk=None):
        """Import prompts from CSV. Matches stage/dimension by name."""
        space = self.get_object()
        csv_file = request.FILES.get('file')
        if not csv_file:
            return Response({'error': 'No file provided.'}, status=status.HTTP_400_BAD_REQUEST)

        try:
            decoded = csv_file.read().decode('utf-8')
        except UnicodeDecodeError:
            return Response({'error': 'File must be UTF-8 encoded CSV.'}, status=status.HTTP_400_BAD_REQUEST)

        reader = csv.DictReader(io.StringIO(decoded))

        # Build lookup maps (case-insensitive)
        stage_map = {}
        dim_map = {}
        for stage in space.stages.all().prefetch_related('dimensions'):
            stage_map[stage.name.lower()] = stage
            for dim in stage.dimensions.all():
                dim_map[(stage.name.lower(), dim.name.lower())] = dim

        VALID_TYPES = {'generic', 'brand_aware', 'brand_specific'}
        VALID_ROLES = {'canonical', 'exploratory', 'stress'}
        VALID_INTENTS = {'compare', 'explain', 'evaluate', 'warn', 'decide'}

        created = 0
        errors = []
        prompts_to_create = []

        for row_num, row in enumerate(reader, start=2):
            stage_name = (row.get('stage') or '').strip()
            dim_name = (row.get('dimension') or '').strip()
            text = (row.get('text') or '').strip()
            prompt_type = (row.get('prompt_type') or 'generic').strip()
            prompt_set_role = (row.get('prompt_set_role') or 'exploratory').strip()
            source = (row.get('source') or 'manual').strip()
            intent_type = (row.get('intent_type') or 'explain').strip()

            if not stage_name and not dim_name and not text:
                continue  # skip blank rows

            row_errors = []
            if not text:
                row_errors.append('text is required')
            if stage_name.lower() not in stage_map:
                row_errors.append(f"stage '{stage_name}' not found")
            elif (stage_name.lower(), dim_name.lower()) not in dim_map:
                row_errors.append(f"dimension '{dim_name}' not found in stage '{stage_name}'")
            if prompt_type not in VALID_TYPES:
                row_errors.append(f"invalid prompt_type '{prompt_type}'")
            if prompt_set_role not in VALID_ROLES:
                row_errors.append(f"invalid prompt_set_role '{prompt_set_role}'")
            if intent_type not in VALID_INTENTS:
                row_errors.append(f"invalid intent_type '{intent_type}'")

            if row_errors:
                errors.append({'row': row_num, 'errors': row_errors})
                continue

            dimension = dim_map[(stage_name.lower(), dim_name.lower())]
            prompts_to_create.append(DecisionPrompt(
                dimension=dimension,
                text=text,
                prompt_type=prompt_type,
                prompt_set_role=prompt_set_role,
                intent_type=intent_type,
                source=source if source in dict(DecisionPrompt.PROMPT_SOURCE_CHOICES) else 'manual',
            ))

        if prompts_to_create:
            DecisionPrompt.objects.bulk_create(prompts_to_create)
            created = len(prompts_to_create)

        return Response({'created': created, 'errors': errors})


class DecisionStageViewSet(OrgScopedQuerysetMixin, viewsets.ModelViewSet):
    """ViewSet for Decision Stage operations."""
    queryset = DecisionStage.objects.all()
    serializer_class = DecisionStageSerializer
    permission_classes = [IsAuthenticated]
    org_filter_path = 'decision_space__brand__organization'
    
    def get_queryset(self):
        """Filter by decision_space if provided."""
        queryset = super().get_queryset()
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


class DecisionDimensionViewSet(OrgScopedQuerysetMixin, viewsets.ModelViewSet):
    """ViewSet for Decision Dimension operations."""
    queryset = DecisionDimension.objects.all()
    serializer_class = DecisionDimensionSerializer
    permission_classes = [IsAuthenticated]
    org_filter_path = 'stage__decision_space__brand__organization'
    
    def get_queryset(self):
        """Filter by stage if provided."""
        queryset = super().get_queryset()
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


class DecisionPromptViewSet(OrgScopedQuerysetMixin, viewsets.ModelViewSet):
    """ViewSet for Decision Prompt operations."""
    queryset = DecisionPrompt.objects.all()
    serializer_class = DecisionPromptSerializer
    permission_classes = [IsAuthenticated]
    org_filter_path = 'dimension__stage__decision_space__brand__organization'
    
    def get_queryset(self):
        """Filter by dimension if provided."""
        queryset = super().get_queryset()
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

    @action(detail=False, methods=['post'], url_path='bulk-delete')
    def bulk_delete(self, request):
        """Delete multiple prompts by ID list."""
        ids = request.data.get('ids', [])
        if not ids:
            return Response({'deleted': 0})
        deleted = DecisionPrompt.objects.filter(id__in=ids).delete()[0]
        return Response({'deleted': deleted})


class CompetitorContextViewSet(OrgScopedQuerysetMixin, viewsets.ModelViewSet):
    """ViewSet for Competitor Context operations."""
    queryset = CompetitorContext.objects.all()
    serializer_class = CompetitorContextSerializer
    permission_classes = [IsAuthenticated]
    org_filter_path = 'decision_space__brand__organization'
    
    def get_queryset(self):
        """Filter by decision_space if provided."""
        queryset = super().get_queryset()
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
