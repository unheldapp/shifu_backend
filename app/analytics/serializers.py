from rest_framework import serializers
from .models import (
    PromptVulnerability, NarrativeSnapshot, NarrativeShift, CompetitiveAlert,
    CompetitorTrend, DimensionTrend, CategoryBenchmark, RunSummary,
)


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


class CompetitorTrendSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True)

    class Meta:
        model = CompetitorTrend
        fields = [
            'id', 'brand', 'brand_name', 'competitor_name', 'sampling_run',
            'share_of_voice', 'brand_share_of_voice', 'win_rate', 'mention_rate',
            'influence_score', 'positive_pct', 'negative_pct', 'neutral_pct',
            'sov_delta', 'win_rate_delta', 'influence_delta',
            'stage_breakdown', 'sample_contexts', 'created_at',
        ]


class RunSummarySerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True)

    class Meta:
        model = RunSummary
        fields = [
            'id', 'brand', 'brand_name', 'sampling_run',
            'overall_score', 'previous_overall_score', 'overall_delta', 'overall_direction',
            'total_signals', 'positive_pct', 'negative_pct', 'cautious_pct',
            'omission_pct', 'risk_flagged_pct',
            'competitor_count', 'top_competitor', 'top_competitor_sov', 'brand_sov',
            'vulnerability_count', 'critical_vulnerabilities',
            'stage_scores', 'strongest_dimension', 'weakest_dimension',
            'biggest_gain', 'biggest_drop', 'created_at',
        ]
