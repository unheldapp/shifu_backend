from rest_framework import serializers
from .models import InfluenceScore, InfluenceDriver


class InfluenceDriverSerializer(serializers.ModelSerializer):
    """Serializer for influence drivers."""

    class Meta:
        model = InfluenceDriver
        fields = [
            'id', 'influence_score', 'signal',
            'raw_contribution', 'weighted_contribution',
            'framing', 'brand_role', 'brand_mentioned',
            'omission_flag', 'confidence_score',
            'evidence_spans', 'prompt_text',
            'stage_name', 'dimension_name',
            'created_at',
        ]
        read_only_fields = fields


class InfluenceScoreListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list views."""
    brand_name = serializers.CharField(source='brand.name', read_only=True)
    direction_arrow = serializers.SerializerMethodField()

    class Meta:
        model = InfluenceScore
        fields = [
            'id', 'sampling_run', 'brand', 'brand_name',
            'level', 'level_ref_id', 'level_ref_name', 'parent_ref_id',
            'score', 'normalized_score',
            'direction', 'direction_arrow', 'delta',
            'confidence_band_low', 'confidence_band_high',
            'signal_count', 'weight_used',
            'created_at',
        ]

    def get_direction_arrow(self, obj):
        return {'up': '↑', 'down': '↓', 'stable': '→', 'new': '●'}.get(obj.direction, '?')


class InfluenceScoreDetailSerializer(serializers.ModelSerializer):
    """Full serializer with nested drivers."""
    brand_name = serializers.CharField(source='brand.name', read_only=True)
    drivers = InfluenceDriverSerializer(many=True, read_only=True)
    direction_arrow = serializers.SerializerMethodField()

    class Meta:
        model = InfluenceScore
        fields = [
            'id', 'sampling_run', 'brand', 'brand_name',
            'decision_space', 'decision_space_version',
            'level', 'level_ref_id', 'level_ref_name', 'parent_ref_id',
            'score', 'normalized_score',
            'direction', 'direction_arrow', 'previous_score', 'delta',
            'confidence_band_low', 'confidence_band_high',
            'signal_count', 'weight_used',
            'metadata', 'drivers',
            'created_at',
        ]
        read_only_fields = fields

    def get_direction_arrow(self, obj):
        return {'up': '↑', 'down': '↓', 'stable': '→', 'new': '●'}.get(obj.direction, '?')


