"""
Serializers for Competitor Analysis.
"""
from rest_framework import serializers
from .models import CompetitorAnalysis
from app.decisionspace.serializers import CompetitorContextSerializer


class CompetitorAnalysisSerializer(serializers.ModelSerializer):
    """Serializer for competitor analysis details."""
    competitor_name = serializers.CharField(source='competitor.name', read_only=True)
    competitor_type = serializers.CharField(source='competitor.competitor_type', read_only=True)
    brand_name = serializers.CharField(source='brand.name', read_only=True)
    decision_space_id = serializers.UUIDField(source='decision_space.id', read_only=True)
    sampling_run_id = serializers.UUIDField(source='sampling_run.id', read_only=True)
    
    class Meta:
        model = CompetitorAnalysis
        fields = [
            'id', 'sampling_run_id', 'competitor', 'competitor_name', 'competitor_type',
            'brand', 'brand_name', 'decision_space_id',
            'mention_count', 'total_responses', 'share_of_voice',
            'ranked_above_brand', 'ranked_below_brand', 'win_rate',
            'positive_mentions', 'neutral_mentions', 'negative_mentions',
            'competitor_influence_score',
            'stage_breakdown', 'dimension_breakdown',
            'sample_mentions', 'analysis_metadata',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'mention_count', 'total_responses', 'share_of_voice',
            'ranked_above_brand', 'ranked_below_brand', 'win_rate',
            'positive_mentions', 'neutral_mentions', 'negative_mentions',
            'competitor_influence_score', 'stage_breakdown', 'dimension_breakdown',
            'sample_mentions', 'analysis_metadata', 'created_at', 'updated_at'
        ]


class CompetitorAnalysisSummarySerializer(serializers.Serializer):
    """Serializer for competitor analysis summary."""
    brand_name = serializers.CharField()
    brand_share_of_voice = serializers.FloatField()
    total_responses = serializers.IntegerField()
    total_competitors = serializers.IntegerField()
    competitors = serializers.ListField()
    sampling_run_id = serializers.UUIDField()
    run_date = serializers.DateTimeField(required=False, allow_null=True)


