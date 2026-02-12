from rest_framework import serializers
from .models import PromptVulnerability, NarrativeSnapshot, NarrativeShift, CompetitiveAlert


class PromptVulnerabilitySerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True)
    prompt_text = serializers.CharField(source='prompt.text', read_only=True)
    dimension_name = serializers.CharField(source='dimension.name', read_only=True, default=None)
    stage_name = serializers.CharField(source='stage.name', read_only=True, default=None)

    class Meta:
        model = PromptVulnerability
        fields = [
            'id', 'brand', 'brand_name', 'sampling_run', 'prompt', 'prompt_text',
            'vulnerability_type', 'severity', 'winning_competitor',
            'dimension', 'dimension_name', 'stage', 'stage_name',
            'detail', 'business_impact_score', 'evidence', 'created_at',
        ]


class NarrativeShiftSerializer(serializers.ModelSerializer):
    class Meta:
        model = NarrativeShift
        fields = [
            'id', 'brand', 'from_snapshot', 'to_snapshot',
            'shift_type', 'description', 'magnitude', 'direction', 'details', 'created_at',
        ]


class NarrativeSnapshotSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True)
    shifts_to = NarrativeShiftSerializer(many=True, read_only=True)

    class Meta:
        model = NarrativeSnapshot
        fields = [
            'id', 'brand', 'brand_name', 'sampling_run', 'snapshot_date',
            'themes', 'brand_positioning', 'sentiment_distribution',
            'share_of_voice', 'top_features', 'top_competitors',
            'shifts_to', 'created_at',
        ]


class NarrativeSnapshotListSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True)

    class Meta:
        model = NarrativeSnapshot
        fields = [
            'id', 'brand', 'brand_name', 'sampling_run', 'snapshot_date',
            'sentiment_distribution', 'share_of_voice', 'created_at',
        ]


class CompetitiveAlertSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True)

    class Meta:
        model = CompetitiveAlert
        fields = [
            'id', 'brand', 'brand_name', 'alert_type', 'severity',
            'title', 'description', 'related_competitor',
            'metric_before', 'metric_after', 'metric_change',
            'sampling_run', 'is_read', 'is_dismissed', 'created_at',
        ]
