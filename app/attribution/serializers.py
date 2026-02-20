from rest_framework import serializers
from .models import (
    ContentAudit, ContentGap, ContentBrief,
    ContentGenerationTask, ResearchArtifact, FactCheckResult,
)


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


# ── Content Generation Serializers ──────────────────────────────────────────

class FactCheckResultSerializer(serializers.ModelSerializer):
    """Serializer for fact-checking results."""

    class Meta:
        model = FactCheckResult
        fields = [
            'id', 'claim', 'verification_status', 'verification_notes',
            'confidence_score', 'sources', 'source_count',
            'paragraph_number', 'is_reliable', 'created_at',
        ]
        read_only_fields = fields


class ResearchArtifactSerializer(serializers.ModelSerializer):
    """Serializer for research artifacts from individual agents."""
    agent_display_name = serializers.CharField(source='get_agent_name_display', read_only=True)

    class Meta:
        model = ResearchArtifact
        fields = [
            'id', 'agent_name', 'agent_display_name',
            'findings', 'key_insights', 'recommendations',
            'confidence_score', 'execution_time_seconds',
            'tokens_used', 'cost_usd', 'error_message', 'created_at',
        ]
        read_only_fields = fields


class ContentGenerationTaskListSerializer(serializers.ModelSerializer):
    """List serializer for content generation tasks."""
    gap_topic = serializers.CharField(source='content_gap.topic', read_only=True)
    brief_title = serializers.CharField(source='content_brief.title', read_only=True)
    cost_per_word = serializers.SerializerMethodField()

    class Meta:
        model = ContentGenerationTask
        fields = [
            'id', 'content_gap', 'content_brief',
            'gap_topic', 'brief_title',
            'status', 'title', 'word_count',
            'eeat_score', 'readability_grade', 'citation_count',
            'semantic_completeness_score', 'is_publication_ready',
            'research_agent_count', 'ai_cost_usd', 'cost_per_word',
            'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_cost_per_word(self, obj):
        return str(obj.cost_per_word)


class ContentGenerationTaskDetailSerializer(serializers.ModelSerializer):
    """Detail serializer for content generation tasks."""
    gap_topic = serializers.CharField(source='content_gap.topic', read_only=True)
    brief_title = serializers.CharField(source='content_brief.title', read_only=True)
    research_artifacts = ResearchArtifactSerializer(many=True, read_only=True)
    fact_checks = FactCheckResultSerializer(many=True, read_only=True)
    cost_per_word = serializers.SerializerMethodField()
    fact_check_pass_rate = serializers.SerializerMethodField()

    class Meta:
        model = ContentGenerationTask
        fields = [
            'id', 'content_gap', 'content_brief',
            'gap_topic', 'brief_title',
            'status', 'title', 'body', 'meta_description',
            'suggested_url_slug', 'target_keywords',
            'internal_links', 'external_citations',
            'eeat_score', 'readability_grade', 'citation_count',
            'word_count', 'semantic_completeness_score',
            'synthesis_report', 'research_agent_count',
            'research_artifacts', 'fact_checks',
            'total_ai_calls', 'total_tokens_input', 'total_tokens_output',
            'ai_cost_usd', 'cost_per_word', 'fact_check_pass_rate',
            'is_publication_ready', 'reviewer_notes',
            'approved_by', 'approved_at',
            'error_message', 'metadata',
            'created_at', 'updated_at',
        ]
        read_only_fields = fields

    def get_cost_per_word(self, obj):
        return str(obj.cost_per_word)

    def get_fact_check_pass_rate(self, obj):
        """Calculate percentage of verified facts."""
        fact_checks = obj.fact_checks.all()
        if not fact_checks:
            return None
        verified_count = sum(1 for fc in fact_checks if fc.verification_status == 'verified')
        return round((verified_count / len(fact_checks)) * 100, 1)
