from django.contrib import admin
from .models import (
    ContentAudit, ContentGap, ContentBrief,
    ContentGenerationTask, ResearchArtifact, FactCheckResult,
)


@admin.register(ContentAudit)
class ContentAuditAdmin(admin.ModelAdmin):
    list_display = [
        'brand', 'status', 'brand_web_presence_score',
        'content_gap_count', 'total_searches', 'created_at',
    ]
    list_filter = ['status', 'created_at']
    search_fields = ['brand__name']
    readonly_fields = ['id', 'created_at', 'updated_at']


@admin.register(ContentGap)
class ContentGapAdmin(admin.ModelAdmin):
    list_display = [
        'topic', 'gap_type', 'severity', 'impact_score',
        'brand_result_count', 'competitor_result_count', 'created_at',
    ]
    list_filter = ['gap_type', 'severity']
    search_fields = ['topic', 'dimension_name']
    readonly_fields = ['id', 'created_at']


@admin.register(ContentBrief)
class ContentBriefAdmin(admin.ModelAdmin):
    list_display = [
        'title', 'content_type', 'priority',
        'estimated_word_count', 'created_at',
    ]
    list_filter = ['content_type', 'priority']
    search_fields = ['title']
    readonly_fields = ['id', 'created_at']


@admin.register(ContentGenerationTask)
class ContentGenerationTaskAdmin(admin.ModelAdmin):
    list_display = [
        'title', 'status', 'eeat_score', 'word_count',
        'citation_count', 'is_publication_ready', 'created_at',
    ]
    list_filter = ['status']
    search_fields = ['title', 'content_gap__topic']
    readonly_fields = [
        'id', 'created_at', 'updated_at',
        'is_publication_ready', 'cost_per_word',
    ]
    fieldsets = (
        ('Status', {
            'fields': ('status', 'error_message'),
        }),
        ('Content', {
            'fields': ('title', 'body', 'meta_description', 'suggested_url_slug'),
        }),
        ('Quality Metrics', {
            'fields': (
                'eeat_score', 'readability_grade', 'citation_count',
                'word_count', 'semantic_completeness_score',
                'is_publication_ready',
            ),
        }),
        ('Research Data', {
            'fields': ('synthesis_report', 'research_agent_count'),
        }),
        ('Cost Tracking', {
            'fields': (
                'total_ai_calls', 'total_tokens_input', 'total_tokens_output',
                'ai_cost_usd', 'cost_per_word',
            ),
        }),
        ('Review', {
            'fields': ('reviewer_notes', 'approved_by', 'approved_at'),
        }),
        ('Relationships', {
            'fields': ('content_gap', 'content_brief'),
        }),
        ('Metadata', {
            'fields': ('metadata', 'created_at', 'updated_at'),
        }),
    )


@admin.register(ResearchArtifact)
class ResearchArtifactAdmin(admin.ModelAdmin):
    list_display = [
        'agent_name', 'generation_task', 'confidence_score',
        'execution_time_seconds', 'cost_usd', 'created_at',
    ]
    list_filter = ['agent_name']
    search_fields = ['generation_task__title']
    readonly_fields = ['id', 'created_at']


@admin.register(FactCheckResult)
class FactCheckResultAdmin(admin.ModelAdmin):
    list_display = [
        'claim_short', 'verification_status', 'confidence_score',
        'source_count', 'is_reliable', 'created_at',
    ]
    list_filter = ['verification_status']
    search_fields = ['claim', 'generation_task__title']
    readonly_fields = ['id', 'created_at', 'is_reliable']

    def claim_short(self, obj):
        return obj.claim[:80] + '...' if len(obj.claim) > 80 else obj.claim
    claim_short.short_description = 'Claim'
