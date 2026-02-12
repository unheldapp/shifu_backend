from django.contrib import admin
from .models import ResponseIntelligence, BrandMention, KnowledgeGraphEdge, CompetitiveSnapshot


@admin.register(ResponseIntelligence)
class ResponseIntelligenceAdmin(admin.ModelAdmin):
    list_display = ['id', 'sampling_execution', 'mention_count', 'processed_at']
    list_filter = ['processed_at']
    readonly_fields = ['processed_at']


@admin.register(BrandMention)
class BrandMentionAdmin(admin.ModelAdmin):
    list_display = ['brand_name', 'mention_count', 'sentiment', 'role', 'is_target_brand', 'is_known_competitor']
    list_filter = ['sentiment', 'role', 'is_target_brand', 'is_known_competitor']
    search_fields = ['brand_name']


@admin.register(KnowledgeGraphEdge)
class KnowledgeGraphEdgeAdmin(admin.ModelAdmin):
    list_display = ['source_type', 'source_name', 'relationship', 'target_type', 'target_name', 'weight', 'observation_count']
    list_filter = ['source_type', 'relationship', 'target_type']
    search_fields = ['source_name', 'target_name']


@admin.register(CompetitiveSnapshot)
class CompetitiveSnapshotAdmin(admin.ModelAdmin):
    list_display = ['brand', 'sampling_run', 'layer3_processed', 'created_at']
    list_filter = ['layer3_processed', 'created_at']
