from django.db import models
from rest_framework import serializers
from .models import (
    DecisionSpace, DecisionStage, DecisionDimension,
    DecisionPrompt, CompetitorContext
)
from app.common.models import AuditLog


class DecisionPromptSerializer(serializers.ModelSerializer):
    """Serializer for Decision Prompt."""
    confidence_level = serializers.CharField(read_only=True)
    confidence_score = serializers.DecimalField(max_digits=3, decimal_places=2, read_only=True)
    
    class Meta:
        model = DecisionPrompt
        fields = [
            'id', 'text', 'prompt_type', 'prompt_set_role', 'confidence_score', 'confidence_level',
            'source', 'is_validated', 'usage_count',
            'last_validated_at', 'validated_by', 'metadata',
            'created_at', 'updated_at'
        ]


class DecisionDimensionSerializer(serializers.ModelSerializer):
    """Serializer for Decision Dimension with nested prompts."""
    prompts = DecisionPromptSerializer(many=True, read_only=True)
    prompt_count = serializers.IntegerField(source='prompts.count', read_only=True)
    
    class Meta:
        model = DecisionDimension
        fields = [
            'id', 'name', 'weight', 'description',
            'prompts', 'prompt_count', 'created_at', 'updated_at'
        ]


class DecisionStageSerializer(serializers.ModelSerializer):
    """Serializer for Decision Stage with nested dimensions."""
    dimensions = DecisionDimensionSerializer(many=True, read_only=True)
    dimension_count = serializers.IntegerField(source='dimensions.count', read_only=True)
    total_weight = serializers.SerializerMethodField()
    
    class Meta:
        model = DecisionStage
        fields = [
            'id', 'name', 'order', 'description',
            'dimensions', 'dimension_count', 'total_weight',
            'created_at', 'updated_at'
        ]
    
    def get_total_weight(self, obj):
        """Calculate total weight of all dimensions in this stage."""
        return sum(d.weight for d in obj.dimensions.all())


class CompetitorContextSerializer(serializers.ModelSerializer):
    """Serializer for Competitor Context."""
    
    class Meta:
        model = CompetitorContext
        fields = ['id', 'name', 'competitor_type', 'metadata', 'created_at', 'updated_at']


class AuditLogSerializer(serializers.ModelSerializer):
    """Serializer for audit log entries."""
    changed_by_username = serializers.CharField(source='changed_by.username', read_only=True)
    
    class Meta:
        model = AuditLog
        fields = [
            'id', 'change_type', 'changed_by_username',
            'change_description', 'old_data', 'new_data',
            'metadata', 'created_at'
        ]


class DecisionSpaceListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list views."""
    stage_count = serializers.IntegerField(source='stages.count', read_only=True)
    dimension_count = serializers.SerializerMethodField()
    total_prompts = serializers.SerializerMethodField()
    sampling_runs_count = serializers.SerializerMethodField()
    created_by_username = serializers.CharField(source='created_by.username', read_only=True)
    brand_id = serializers.CharField(source='brand.brand_id', read_only=True)
    brand_name = serializers.CharField(source='brand.name', read_only=True)
    brand_slug = serializers.CharField(source='brand.slug', read_only=True)
    
    class Meta:
        model = DecisionSpace
        fields = [
            'id', 'brand', 'brand_id', 'brand_name', 'brand_slug', 'vertical',
            'target_market', 'specific_category', 'version', 'is_active', 'stage_count',
            'dimension_count', 'total_prompts', 'sampling_runs_count',
            'created_by_username', 'created_at', 'updated_at'
        ]
    
    def get_dimension_count(self, obj):
        from .models import DecisionDimension
        return DecisionDimension.objects.filter(stage__decision_space=obj).count()
    
    def get_total_prompts(self, obj):
        from .models import DecisionPrompt
        return DecisionPrompt.objects.filter(dimension__stage__decision_space=obj).count()
    
    def get_sampling_runs_count(self, obj):
        from app.sampling.models import SamplingRun
        return SamplingRun.objects.filter(decision_space=obj).count()


class DecisionSpaceDetailSerializer(serializers.ModelSerializer):
    """Full serializer for decision space with all nested data."""
    from app.brand.serializers import BrandListSerializer
    
    stages = DecisionStageSerializer(many=True, read_only=True)
    competitors = CompetitorContextSerializer(many=True, read_only=True)
    version_history = serializers.SerializerMethodField()
    brand_detail = BrandListSerializer(source='brand', read_only=True)
    created_by_username = serializers.CharField(source='created_by.username', read_only=True)
    parent_version_number = serializers.IntegerField(source='parent_version.version', read_only=True)
    brand_id = serializers.CharField(source='brand.brand_id', read_only=True)
    brand_name = serializers.CharField(source='brand.name', read_only=True)
    
    class Meta:
        model = DecisionSpace
        fields = [
            'id', 'brand', 'brand_id', 'brand_name', 'brand_detail', 'vertical',
            'target_market', 'specific_category', 'version', 'is_active', 'metadata',
            'stages', 'competitors', 'version_history',
            'created_by_username', 'parent_version_number',
            'created_at', 'updated_at'
        ]
    
    def get_version_history(self, obj):
        """Get audit logs via ContentType generic relation."""
        from django.contrib.contenttypes.models import ContentType
        ct = ContentType.objects.get_for_model(obj)
        logs = AuditLog.objects.filter(content_type=ct, object_id=str(obj.id)).order_by('-created_at')[:20]
        return AuditLogSerializer(logs, many=True).data


class DecisionSpaceCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating a new decision space."""
    brand_id = serializers.CharField(write_only=True, required=False, help_text="Brand ID to link to (alternative to brand)")

    target_market = serializers.ChoiceField(choices=[('B2B', 'B2B'), ('B2C', 'B2C')], help_text="Target market (B2B or B2C)")
    specific_category = serializers.CharField(required=False, allow_blank=True, help_text="Specific category (inherits from brand if not provided)")

    class Meta:
        model = DecisionSpace
        fields = ['id', 'brand', 'brand_id', 'vertical', 'target_market', 'specific_category', 'version', 'metadata']
        read_only_fields = ['id', 'version']
        extra_kwargs = {'brand': {'required': False}}
        validators = []  # version auto-incremented in create(); skip UniqueTogetherValidator
    
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Set queryset for brand field dynamically
        from app.brand.models import Brand
        self.fields['brand'] = serializers.PrimaryKeyRelatedField(
            queryset=Brand.objects.all(),
            required=False,
            help_text="Brand instance to link to"
        )
    
    def create(self, validated_data):
        """Create decision space and log the creation."""
        brand_id = validated_data.pop('brand_id', None)
        brand = validated_data.get('brand')
        
        # If brand_id provided but not brand, look up brand
        if brand_id and not brand:
            from app.brand.models import Brand
            try:
                brand = Brand.objects.get(brand_id=brand_id)
            except Brand.DoesNotExist:
                raise serializers.ValidationError(f"Brand with brand_id '{brand_id}' not found")
        
        if not brand:
            raise serializers.ValidationError("Either 'brand' or 'brand_id' must be provided")
        
        validated_data['brand'] = brand
        
        # Inherit specific_category from brand if not provided
        specific_category = validated_data.get('specific_category', '')
        if not specific_category and brand.specific_category:
            specific_category = brand.specific_category
        validated_data['specific_category'] = specific_category

        user = self.context['request'].user if self.context.get('request') else None

        # Auto-increment version for same brand + target_market
        max_version = DecisionSpace.objects.filter(
            brand=brand,
            target_market=validated_data.get('target_market', 'B2C'),
        ).aggregate(models.Max('version'))['version__max'] or 0
        validated_data['version'] = max_version + 1

        decision_space = DecisionSpace.objects.create(
            **validated_data,
            created_by=user if (user and user.is_authenticated) else None
        )
        
        # Log creation
        AuditLog.log_change(
            instance=decision_space,
            change_type='created',
            change_description=f"Decision space created for {decision_space.brand.name}",
            changed_by=user if user.is_authenticated else None
        )
        
        return decision_space


class DecisionStageCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating a decision stage."""
    
    class Meta:
        model = DecisionStage
        fields = ['decision_space', 'name', 'order', 'description']


class DecisionDimensionCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating a decision dimension."""
    
    class Meta:
        model = DecisionDimension
        fields = ['stage', 'name', 'weight', 'description']


class DecisionPromptCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating a decision prompt."""
    confidence_level = serializers.CharField(write_only=True, required=False, help_text="Categorical level: 'low', 'medium', or 'high'")
    confidence_score = serializers.DecimalField(
        max_digits=3,
        decimal_places=2,
        required=False,
        help_text="Numeric score (0.0 to 1.0)"
    )

    class Meta:
        model = DecisionPrompt
        fields = [
            'dimension', 'text', 'prompt_type', 'prompt_set_role', 'intent_type',
            'confidence_score', 'confidence_level',
            'source', 'is_validated', 'metadata'
        ]
    
    def create(self, validated_data):
        """Create prompt, handling both confidence_level and confidence_score."""
        confidence_level = validated_data.pop('confidence_level', None)
        confidence_score = validated_data.get('confidence_score')
        
        # If confidence_level provided, convert to score
        if confidence_level and not confidence_score:
            prompt = DecisionPrompt()
            prompt.confidence_level = confidence_level
            validated_data['confidence_score'] = prompt.confidence_score
        
        # Default to 0.50 if neither provided
        if not validated_data.get('confidence_score'):
            validated_data['confidence_score'] = 0.50
        
        return DecisionPrompt.objects.create(**validated_data)

