from rest_framework import serializers
from .models import ContentAudit, ContentGap, ContentBrief


class ContentBriefSerializer(serializers.ModelSerializer):
    class Meta:
        model = ContentBrief
        fields = [
            'id', 'content_gap', 'title', 'content_type',
            'target_keywords', 'outline', 'key_points',
            'target_audience', 'competitor_content_to_beat',
            'differentiators', 'estimated_word_count', 'priority',
            'created_at',
        ]
        read_only_fields = fields


class ContentGapListSerializer(serializers.ModelSerializer):
    brief_count = serializers.SerializerMethodField()

    class Meta:
        model = ContentGap
        fields = [
            'id', 'content_audit', 'action_recommendation',
            'gap_type', 'topic', 'dimension_name', 'stage_name',
            'brand_result_count', 'competitor_result_count',
            'severity', 'impact_score',
            'analysis', 'recommendation',
            'brief_count', 'created_at',
        ]
        read_only_fields = fields

    def get_brief_count(self, obj):
        return obj.briefs.count()


class ContentGapDetailSerializer(serializers.ModelSerializer):
    briefs = ContentBriefSerializer(many=True, read_only=True)

    class Meta:
        model = ContentGap
        fields = [
            'id', 'content_audit', 'action_recommendation',
            'gap_type', 'topic', 'dimension_name', 'stage_name',
            'search_query_brand', 'search_query_competitor',
            'brand_search_results', 'competitor_search_results',
            'brand_result_count', 'competitor_result_count',
            'severity', 'impact_score',
            'analysis', 'recommendation',
            'briefs', 'metadata', 'created_at',
        ]
        read_only_fields = fields


class ContentAuditListSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True)
    total_cost_usd = serializers.SerializerMethodField()

    class Meta:
        model = ContentAudit
        fields = [
            'id', 'sampling_run', 'brand', 'brand_name',
            'status', 'brand_web_presence_score',
            'content_gap_count', 'executive_summary',
            'total_searches', 'total_pages_fetched', 'total_ai_calls',
            'total_cost_usd',
            'created_at',
        ]
        read_only_fields = fields

    def get_total_cost_usd(self, obj):
        return str(obj.total_cost_usd)


class ContentAuditDetailSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True)
    gaps = ContentGapListSerializer(many=True, read_only=True)
    total_cost_usd = serializers.SerializerMethodField()

    class Meta:
        model = ContentAudit
        fields = [
            'id', 'sampling_run', 'brand', 'brand_name',
            'decision_space', 'action_plan',
            'status', 'brand_web_presence_score',
            'content_gap_count', 'competitor_advantage_summary',
            'executive_summary',
            'total_searches', 'total_pages_fetched', 'total_ai_calls',
            'search_cost_usd', 'ai_cost_usd', 'total_cost_usd',
            'error_message', 'gaps', 'metadata',
            'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_total_cost_usd(self, obj):
        return str(obj.total_cost_usd)
