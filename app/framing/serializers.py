from rest_framework import serializers
from .models import DecisionSignal
from app.brand.serializers import BrandListSerializer
from app.decisionspace.serializers import DecisionPromptSerializer, DecisionSpaceListSerializer
from app.sampling.serializers import SamplingRunListSerializer, SamplingPromptExecutionSerializer


class DecisionSignalListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list views."""
    brand_info = BrandListSerializer(source='brand', read_only=True)
    prompt_text = serializers.CharField(source='prompt.text', read_only=True)
    prompt_type = serializers.CharField(source='prompt.prompt_type', read_only=True, default='')
    stage_name = serializers.SerializerMethodField()
    dimension_name = serializers.SerializerMethodField()
    response_snippet = serializers.SerializerMethodField()
    decision_space_info = DecisionSpaceListSerializer(source='decision_space', read_only=True)

    def get_stage_name(self, obj):
        try:
            return obj.prompt.dimension.stage.name
        except (AttributeError, Exception):
            return ''

    def get_dimension_name(self, obj):
        try:
            return obj.prompt.dimension.name
        except (AttributeError, Exception):
            return ''

    def get_response_snippet(self, obj):
        try:
            text = obj.sampling_execution.response_text
            if text:
                return text[:2000]
        except (AttributeError, Exception):
            pass
        return ''

    class Meta:
        model = DecisionSignal
        fields = [
            'id', 'brand', 'brand_info', 'prompt', 'prompt_text',
            'prompt_type', 'stage_name', 'dimension_name', 'response_snippet',
            'decision_space', 'decision_space_info',
            'brand_mentioned', 'brand_role', 'framing',
            'comparative_position', 'omission_flag', 'confidence_score',
            'evidence_spans',
            'attribution_reason', 'attribution_factors', 'source_indicators',
            'classification_tier', 'classification_model',
            'metadata', 'created_at'
        ]


class DecisionSignalDetailSerializer(serializers.ModelSerializer):
    """Full serializer for decision signal details."""
    brand_info = BrandListSerializer(source='brand', read_only=True)
    prompt_info = DecisionPromptSerializer(source='prompt', read_only=True)
    decision_space_info = DecisionSpaceListSerializer(source='decision_space', read_only=True)
    sampling_run_info = SamplingRunListSerializer(source='sampling_run', read_only=True)
    sampling_execution_info = SamplingPromptExecutionSerializer(source='sampling_execution', read_only=True)
    
    class Meta:
        model = DecisionSignal
        fields = [
            'id', 'sampling_run', 'sampling_run_info',
            'sampling_execution', 'sampling_execution_info',
            'prompt', 'prompt_info',
            'brand', 'brand_info',
            'decision_space', 'decision_space_info',
            'decision_space_version',
            'brand_mentioned', 'brand_role', 'framing',
            'comparative_position', 'omission_flag', 'confidence_score',
            'evidence_spans',
            'attribution_reason', 'attribution_factors', 'source_indicators',
            'classification_tier', 'classification_model',
            'metadata', 'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'sampling_run', 'sampling_execution', 'prompt', 'brand',
            'decision_space', 'decision_space_version',
            'brand_mentioned', 'brand_role', 'framing',
            'comparative_position', 'omission_flag', 'confidence_score',
            'evidence_spans',
            'attribution_reason', 'attribution_factors', 'source_indicators',
            'classification_tier', 'classification_model',
            'metadata', 'created_at', 'updated_at'
        ]


class DecisionSignalSerializer(serializers.ModelSerializer):
    """Default serializer (alias for detail serializer)."""
    
    class Meta:
        model = DecisionSignal
        fields = '__all__'
        read_only_fields = [
            'id', 'created_at', 'updated_at'
        ]


