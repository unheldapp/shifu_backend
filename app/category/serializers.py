"""
Serializers for the Category Intelligence Engine.
"""
from rest_framework import serializers

from .models import (
    CategoryProfile,
    CategoryScan,
    CategoryPrompt,
    CategoryScanExecution,
    CategoryBrandMention,
    CategoryBrandIndex,
    ConversationThread,
    ConversationTurn,
)


class CategoryProfileSerializer(serializers.ModelSerializer):
    """Full serializer for category profile detail views."""
    scans_count = serializers.IntegerField(read_only=True, source='scans.count')
    created_by_username = serializers.CharField(
        source='created_by.username', read_only=True, default=None
    )

    class Meta:
        model = CategoryProfile
        fields = [
            'id', 'name', 'slug', 'industry', 'description',
            'sub_categories', 'key_entities', 'buyer_personas',
            'target_regions', 'known_brands',
            'ai_enrichment', 'enrichment_status',
            'organization', 'created_by', 'created_by_username',
            'is_active', 'scans_count',
            'created_at', 'updated_at',
        ]
        read_only_fields = [
            'id', 'slug', 'ai_enrichment', 'enrichment_status',
            'organization', 'created_by', 'created_by_username',
            'is_active', 'scans_count',
            'created_at', 'updated_at',
        ]


class CategoryProfileListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for category list views."""
    scans_count = serializers.IntegerField(read_only=True, source='scans.count')

    class Meta:
        model = CategoryProfile
        fields = [
            'id', 'name', 'slug', 'industry',
            'is_active', 'scans_count', 'created_at',
        ]
        read_only_fields = fields


class CategoryScanSerializer(serializers.ModelSerializer):
    """Read-only serializer for category scan results."""
    category_name = serializers.CharField(source='category.name', read_only=True)
    success_rate = serializers.FloatField(read_only=True)

    class Meta:
        model = CategoryScan
        fields = [
            'id', 'category', 'category_name',
            'status', 'scan_type',
            'total_prompts', 'completed_prompts', 'failed_prompts',
            'total_tokens', 'estimated_cost',
            'brands_discovered', 'total_mentions',
            'model_used', 'success_rate',
            'started_at', 'completed_at',
            'metadata', 'error_message',
            'created_at', 'updated_at',
        ]
        read_only_fields = fields


class CategoryPromptSerializer(serializers.ModelSerializer):
    """Serializer for listing / reading category prompts."""
    category_name = serializers.CharField(source='category.name', read_only=True)
    category_slug = serializers.SlugField(source='category.slug', read_only=True)

    class Meta:
        model = CategoryPrompt
        fields = [
            'id', 'category', 'category_name', 'category_slug',
            'text', 'stage', 'dimension', 'intent_type',
            'persona', 'prompt_role', 'source',
            'confidence_score', 'is_active', 'metadata',
            'created_at', 'updated_at',
        ]
        read_only_fields = fields


class CategoryScanExecutionSerializer(serializers.ModelSerializer):
    """Serializer for individual scan executions."""

    class Meta:
        model = CategoryScanExecution
        fields = [
            'id', 'scan', 'prompt',
            'status', 'model', 'temperature',
            'response_text', 'tokens_used',
            'prompt_tokens', 'completion_tokens',
            'estimated_cost', 'extraction_completed', 'embedding_stored',
            'error_message', 'started_at', 'completed_at',
            'created_at', 'updated_at',
        ]
        read_only_fields = fields


class CategoryBrandMentionSerializer(serializers.ModelSerializer):
    """Serializer for brand mentions extracted from scan responses."""

    class Meta:
        model = CategoryBrandMention
        fields = [
            'id', 'execution', 'scan',
            'brand_name', 'raw_name',
            'mention_position', 'character_offset',
            'paragraph_number', 'context_sentence',
            'sentiment', 'role',
            'adjectives', 'features',
            'problems_addressed', 'trust_signals',
            'created_at',
        ]
        read_only_fields = fields


class CategoryBrandIndexSerializer(serializers.ModelSerializer):
    """Serializer for aggregated brand index metrics."""
    is_trending_up = serializers.BooleanField(read_only=True)
    is_trending_down = serializers.BooleanField(read_only=True)
    dominant_role = serializers.CharField(read_only=True)

    class Meta:
        model = CategoryBrandIndex
        fields = [
            'id', 'scan', 'category', 'brand_name',
            # Core metrics
            'mention_rate', 'first_mention_share', 'share_of_voice',
            'avg_sentiment_score', 'avg_position',
            'total_mentions', 'total_prompts_appeared',
            # Role breakdown
            'recommended_count', 'compared_count',
            'warned_count', 'listed_count',
            # Stage and attribute breakdowns
            'stage_metrics', 'top_adjectives', 'top_features',
            'top_problems', 'top_trust_signals',
            'co_occurring_brands',
            # Deltas
            'mention_rate_delta', 'first_mention_share_delta', 'sov_delta',
            # Multi-turn funnel metrics
            'funnel_survival_rate', 'funnel_appearance_rate',
            'avg_final_position', 'recommendation_hold_rate',
            'elimination_triggers',
            'total_conversations', 'survived_conversations',
            # Misc
            'embedding_id', 'rank',
            # Computed properties
            'is_trending_up', 'is_trending_down', 'dominant_role',
            'created_at',
        ]
        read_only_fields = fields


class ScanComparisonSerializer(serializers.Serializer):
    """Serializer for the output of compare_scans (drift analysis)."""
    current_scan_id = serializers.UUIDField()
    previous_scan_id = serializers.UUIDField()
    new_entrants = serializers.ListField()
    exits = serializers.ListField()
    risers = serializers.ListField()
    fallers = serializers.ListField()
    stable = serializers.ListField()
    rank_changes = serializers.ListField()
    summary = serializers.DictField()


# ===========================================================================
# Multi-Turn Conversation Serializers
# ===========================================================================

class ConversationTurnSerializer(serializers.ModelSerializer):
    """Serializer for individual conversation turns."""

    class Meta:
        model = ConversationTurn
        fields = [
            'id', 'thread', 'turn_number', 'role', 'strategy',
            'content', 'brands_mentioned', 'brand_positions',
            'tokens_used', 'prompt_tokens', 'completion_tokens',
            'estimated_cost', 'created_at',
        ]
        read_only_fields = fields


class ConversationThreadSerializer(serializers.ModelSerializer):
    """Serializer for conversation threads with nested turns."""
    turns = ConversationTurnSerializer(many=True, read_only=True)
    category_name = serializers.CharField(source='category.name', read_only=True)
    seed_prompt_text = serializers.CharField(
        source='seed_prompt.text', read_only=True
    )
    seed_prompt_stage = serializers.CharField(
        source='seed_prompt.stage', read_only=True
    )
    survivor_brands = serializers.ListField(read_only=True)
    eliminated_brands = serializers.ListField(read_only=True)
    funnel_survival_rate = serializers.FloatField(read_only=True)

    class Meta:
        model = ConversationThread
        fields = [
            'id', 'scan', 'category', 'category_name',
            'seed_prompt', 'seed_prompt_text', 'seed_prompt_stage',
            'persona_config', 'model', 'total_turns',
            'status', 'brands_by_turn', 'funnel_data',
            'total_tokens', 'estimated_cost',
            'error_message',
            'started_at', 'completed_at',
            'metadata',
            # Computed
            'survivor_brands', 'eliminated_brands', 'funnel_survival_rate',
            # Nested
            'turns',
            'created_at', 'updated_at',
        ]
        read_only_fields = fields


class ConversationThreadListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for listing conversation threads."""
    category_name = serializers.CharField(source='category.name', read_only=True)
    persona_name = serializers.SerializerMethodField()
    funnel_survival_rate = serializers.FloatField(read_only=True)

    class Meta:
        model = ConversationThread
        fields = [
            'id', 'scan', 'category_name',
            'persona_name', 'model', 'total_turns',
            'status', 'brands_by_turn', 'funnel_survival_rate',
            'total_tokens', 'estimated_cost',
            'started_at', 'completed_at',
            'created_at',
        ]
        read_only_fields = fields

    def get_persona_name(self, obj):
        return (obj.persona_config or {}).get('name', 'default')


class ConversationFunnelSummarySerializer(serializers.Serializer):
    """Serializer for aggregated funnel analysis across all threads in a scan."""
    total_threads = serializers.IntegerField()
    completed_threads = serializers.IntegerField()
    avg_survival_rate = serializers.FloatField()
    avg_brands_turn_1 = serializers.FloatField()
    avg_brands_final = serializers.FloatField()
    most_resilient_brands = serializers.ListField()
    most_eliminated_brands = serializers.ListField()
    recommendation_consistency = serializers.FloatField()
    top_elimination_triggers = serializers.ListField()


# ===========================================================================
# Perturbation Analysis Serializers
# ===========================================================================

class PerturbationAnalysisSerializer(serializers.Serializer):
    """Serializer for perturbation / sensitivity analysis results."""
    scan_id = serializers.UUIDField()
    base_prompt = serializers.CharField()
    dimensions_tested = serializers.ListField()
    sensitivity_matrix = serializers.DictField()
    territory_map = serializers.DictField()
    perturbations_count = serializers.IntegerField()
    repetitions = serializers.IntegerField()
    progressive = serializers.BooleanField()
    computed_at = serializers.CharField()


class BrandTerritorySerializer(serializers.Serializer):
    """Serializer for brand territory analysis."""
    brand = serializers.CharField()
    owned_territories = serializers.ListField()
    advantage_modifiers = serializers.ListField()
    neutral_modifiers = serializers.ListField()
    weak_modifiers = serializers.ListField()
    invisible_in = serializers.ListField()
    opportunities = serializers.ListField()
    vulnerabilities = serializers.ListField()


# ===========================================================================
# Source Attribution Serializers (WHY Layer)
# ===========================================================================

class BrandSourceProfileSerializer(serializers.Serializer):
    """Serializer for brand source profile."""
    brand = serializers.CharField()
    total_citations = serializers.IntegerField()
    unique_domains = serializers.IntegerField()
    avg_authority_score = serializers.FloatField()
    source_distribution = serializers.DictField()
    top_sources = serializers.ListField()


class SourceGapSerializer(serializers.Serializer):
    """Serializer for source gap analysis."""
    brand = serializers.CharField()
    competitor = serializers.CharField()
    gaps = serializers.ListField()
    strengths = serializers.ListField()


class ContentPlaybookSerializer(serializers.Serializer):
    """Serializer for content playbook recommendations."""
    brand = serializers.CharField()
    competitors_analyzed = serializers.ListField()
    recommendations = serializers.ListField()
