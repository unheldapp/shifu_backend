from django.contrib import admin
from .models import (
    DecisionSpace, DecisionStage, DecisionDimension,
    DecisionPrompt, CompetitorContext
)
from app.common.models import AuditLog


@admin.register(DecisionSpace)
class DecisionSpaceAdmin(admin.ModelAdmin):
    list_display = ['brand_name_display', 'brand_id_display', 'vertical', 'target_market', 'specific_category', 'version', 'is_active', 'created_at']
    list_filter = ['vertical', 'target_market', 'is_active', 'brand__industry', 'created_at']
    search_fields = ['brand__name', 'brand__brand_id', 'brand__slug']
    readonly_fields = ['created_at', 'updated_at', 'parent_version', 'brand_id_display', 'brand_name_display']
    fieldsets = (
        ('Basic Information', {
            'fields': ('brand', 'brand_id_display', 'brand_name_display', 'vertical', 'version', 'is_active')
        }),
        ('Relations', {
            'fields': ('parent_version', 'created_by')
        }),
        ('Metadata', {
            'fields': ('metadata',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at')
        }),
    )
    
    def brand_name_display(self, obj):
        return obj.brand.name
    brand_name_display.short_description = 'Brand Name'
    
    def brand_id_display(self, obj):
        return obj.brand.brand_id
    brand_id_display.short_description = 'Brand ID'


@admin.register(DecisionStage)
class DecisionStageAdmin(admin.ModelAdmin):
    list_display = ['name', 'decision_space', 'order', 'created_at']
    list_filter = ['decision_space', 'created_at']
    search_fields = ['name', 'description']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(DecisionDimension)
class DecisionDimensionAdmin(admin.ModelAdmin):
    list_display = ['name', 'stage', 'weight', 'created_at']
    list_filter = ['stage__decision_space', 'created_at']
    search_fields = ['name', 'description']
    readonly_fields = ['created_at', 'updated_at']


@admin.register(DecisionPrompt)
class DecisionPromptAdmin(admin.ModelAdmin):
    list_display = ['text_preview', 'dimension', 'prompt_type', 'confidence_score', 'confidence_level_display', 'source', 'is_validated', 'created_at']
    list_filter = ['prompt_type', 'source', 'is_validated', 'dimension__stage__decision_space', 'created_at']
    search_fields = ['text']
    readonly_fields = ['created_at', 'updated_at', 'confidence_level_display']
    
    def text_preview(self, obj):
        return obj.text[:100] + '...' if len(obj.text) > 100 else obj.text
    text_preview.short_description = 'Text'
    
    def confidence_level_display(self, obj):
        return obj.confidence_level
    confidence_level_display.short_description = 'Confidence Level'


@admin.register(CompetitorContext)
class CompetitorContextAdmin(admin.ModelAdmin):
    list_display = ['name', 'decision_space', 'competitor_type', 'created_at']
    list_filter = ['competitor_type', 'decision_space', 'created_at']
    search_fields = ['name']


# DecisionSpaceVersionHistory has been moved to app.common.models.AuditLog
# AuditLog is registered in app.common.admin

