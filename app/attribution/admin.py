from django.contrib import admin
from .models import ContentAudit, ContentGap, ContentBrief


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
