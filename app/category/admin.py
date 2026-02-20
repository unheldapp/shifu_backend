from django.contrib import admin
from django.utils import timezone
from .models import (
    CategoryProfile,
    CategoryScan,
    CategoryPrompt,
    CategoryScanExecution,
    CategoryBrandMention,
    CategoryBrandIndex,
    DiscoveredBrand,
)


@admin.register(CategoryProfile)
class CategoryProfileAdmin(admin.ModelAdmin):
    list_display = [
        'name', 'industry', 'is_active', 'enrichment_status',
        'scans_count_display', 'created_at',
    ]
    list_filter = ['industry', 'is_active', 'enrichment_status', 'created_at']
    search_fields = ['name', 'slug', 'description']
    readonly_fields = ['created_at', 'updated_at', 'scans_count_display']
    prepopulated_fields = {'slug': ('name',)}
    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'slug', 'industry', 'description', 'is_active')
        }),
        ('Category Intelligence', {
            'fields': (
                'sub_categories', 'key_entities', 'buyer_personas',
                'target_regions', 'known_brands',
            )
        }),
        ('AI Enrichment', {
            'fields': ('ai_enrichment', 'enrichment_status')
        }),
        ('Organization', {
            'fields': ('organization', 'created_by')
        }),
        ('Statistics', {
            'fields': ('scans_count_display',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at')
        }),
    )

    def scans_count_display(self, obj):
        return obj.scans.count()
    scans_count_display.short_description = 'Scans'


@admin.register(CategoryScan)
class CategoryScanAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'category', 'status', 'scan_type',
        'total_prompts', 'completed_prompts', 'failed_prompts',
        'brands_discovered', 'total_mentions',
        'estimated_cost', 'model_used', 'created_at',
    ]
    list_filter = ['status', 'scan_type', 'model_used', 'created_at']
    search_fields = ['id', 'category__name', 'error_message']
    readonly_fields = [
        'id', 'created_at', 'updated_at', 'started_at', 'completed_at',
        'total_prompts', 'completed_prompts', 'failed_prompts',
        'total_tokens', 'estimated_cost',
        'brands_discovered', 'total_mentions',
        'success_rate_display',
    ]
    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'category', 'status', 'scan_type', 'model_used')
        }),
        ('Statistics', {
            'fields': (
                'total_prompts', 'completed_prompts', 'failed_prompts',
                'success_rate_display', 'brands_discovered', 'total_mentions',
            )
        }),
        ('Cost Tracking', {
            'fields': ('total_tokens', 'estimated_cost')
        }),
        ('Timing', {
            'fields': ('started_at', 'completed_at')
        }),
        ('Metadata', {
            'fields': ('metadata', 'error_message')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at')
        }),
    )

    def success_rate_display(self, obj):
        return f"{obj.success_rate:.1f}%"
    success_rate_display.short_description = 'Success Rate'


@admin.register(CategoryPrompt)
class CategoryPromptAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'category', 'prompt_preview', 'stage', 'dimension',
        'intent_type', 'prompt_role', 'source',
        'confidence_score', 'is_active', 'created_at',
    ]
    list_filter = ['stage', 'intent_type', 'prompt_role', 'source', 'is_active', 'category']
    search_fields = ['text', 'dimension', 'persona', 'category__name']
    readonly_fields = ['created_at', 'updated_at']
    fieldsets = (
        ('Basic Information', {
            'fields': ('category', 'text', 'is_active')
        }),
        ('Classification', {
            'fields': ('stage', 'dimension', 'intent_type', 'persona', 'prompt_role', 'source')
        }),
        ('Quality', {
            'fields': ('confidence_score',)
        }),
        ('Metadata', {
            'fields': ('metadata',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at')
        }),
    )

    def prompt_preview(self, obj):
        return obj.text[:100] + '...' if len(obj.text) > 100 else obj.text
    prompt_preview.short_description = 'Prompt'


@admin.register(CategoryScanExecution)
class CategoryScanExecutionAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'scan', 'prompt_preview', 'status', 'model',
        'tokens_used', 'estimated_cost', 'extraction_completed', 'created_at',
    ]
    search_fields = ['id', 'prompt__text', 'response_text', 'error_message']
    list_filter = ['status', 'model', 'extraction_completed', 'created_at']
    readonly_fields = [
        'id', 'created_at', 'updated_at', 'started_at', 'completed_at',
    ]

    def prompt_preview(self, obj):
        return obj.prompt.text[:80] + '...' if len(obj.prompt.text) > 80 else obj.prompt.text
    prompt_preview.short_description = 'Prompt'


@admin.register(CategoryBrandMention)
class CategoryBrandMentionAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'brand_name', 'raw_name', 'scan', 'mention_position',
        'sentiment', 'role', 'created_at',
    ]
    search_fields = ['brand_name', 'raw_name', 'context_sentence']
    list_filter = ['sentiment', 'role', 'created_at']


@admin.register(CategoryBrandIndex)
class CategoryBrandIndexAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'brand_name', 'category', 'scan',
        'mention_rate', 'first_mention_share', 'share_of_voice',
        'avg_sentiment_score', 'avg_position', 'total_mentions',
        'rank', 'dominant_role_display', 'created_at',
    ]
    list_filter = ['category', 'scan', 'created_at']
    search_fields = ['brand_name', 'category__name']
    readonly_fields = [
        'scan', 'category', 'brand_name',
        'mention_rate', 'first_mention_share', 'share_of_voice',
        'avg_sentiment_score', 'avg_position',
        'total_mentions', 'total_prompts_appeared',
        'recommended_count', 'compared_count', 'warned_count', 'listed_count',
        'stage_metrics', 'top_adjectives', 'top_features',
        'top_problems', 'top_trust_signals', 'co_occurring_brands',
        'mention_rate_delta', 'first_mention_share_delta', 'sov_delta',
        'embedding_id', 'rank', 'created_at',
    ]
    fieldsets = (
        ('Identification', {
            'fields': ('scan', 'category', 'brand_name', 'rank')
        }),
        ('V1 Core Metrics', {
            'fields': ('mention_rate', 'first_mention_share', 'share_of_voice', 'avg_sentiment_score')
        }),
        ('Position Metrics', {
            'fields': ('avg_position', 'total_mentions', 'total_prompts_appeared')
        }),
        ('Role Breakdown', {
            'fields': ('recommended_count', 'compared_count', 'warned_count', 'listed_count')
        }),
        ('Stage Breakdown', {
            'fields': ('stage_metrics',)
        }),
        ('Top Attributes', {
            'fields': ('top_adjectives', 'top_features', 'top_problems', 'top_trust_signals')
        }),
        ('Co-occurrence', {
            'fields': ('co_occurring_brands',)
        }),
        ('Deltas (vs Previous Scan)', {
            'fields': ('mention_rate_delta', 'first_mention_share_delta', 'sov_delta')
        }),
        ('Embedding', {
            'fields': ('embedding_id',)
        }),
        ('Timestamps', {
            'fields': ('created_at',)
        }),
    )

    def dominant_role_display(self, obj):
        return obj.dominant_role
    dominant_role_display.short_description = 'Dominant Role'


@admin.register(DiscoveredBrand)
class DiscoveredBrandAdmin(admin.ModelAdmin):
    list_display = [
        'brand_name', 'category', 'mention_count', 'prompt_count', 
        'status', 'first_seen', 'last_seen', 'reviewed_at'
    ]
    list_filter = ['status', 'category', 'first_seen', 'reviewed_at']
    search_fields = ['brand_name', 'category__name']
    readonly_fields = ['first_seen', 'last_seen']
    ordering = ['-mention_count', '-last_seen']
    
    fieldsets = (
        ('Brand Information', {
            'fields': ('category', 'brand_name', 'status')
        }),
        ('Occurrence Metrics', {
            'fields': ('mention_count', 'prompt_count')
        }),
        ('Context for Review', {
            'fields': ('sample_contexts',)
        }),
        ('Review Status', {
            'fields': ('reviewed_at',)
        }),
        ('Timestamps', {
            'fields': ('first_seen', 'last_seen')
        }),
    )
    
    actions = ['approve_brands', 'reject_brands']
    
    def approve_brands(self, request, queryset):
        """Bulk action to approve selected discovered brands."""
        count = 0
        for discovered_brand in queryset:
            discovered_brand.approve()
            count += 1
        
        self.message_user(
            request, 
            f"Successfully approved {count} discovered brand(s). "
            f"REMINDER: Add these brands to the category JSON registry for future scans."
        )
    approve_brands.short_description = "Approve selected discovered brands"
    
    def reject_brands(self, request, queryset):
        """Bulk action to reject selected discovered brands.""" 
        count = 0
        for discovered_brand in queryset:
            discovered_brand.reject()
            count += 1
            
        self.message_user(request, f"Successfully rejected {count} discovered brand(s).")
    reject_brands.short_description = "Reject selected discovered brands"
