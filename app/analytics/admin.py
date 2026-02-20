from django.contrib import admin
from .models import (
    PromptVulnerability, NarrativeSnapshot, NarrativeShift, CompetitiveAlert,
    CompetitorTrend, DimensionTrend, CategoryBenchmark, RunSummary,
)


@admin.register(PromptVulnerability)
class PromptVulnerabilityAdmin(admin.ModelAdmin):
    list_display = ['brand', 'vulnerability_type', 'severity', 'business_impact_score', 'winning_competitor', 'created_at']
    list_filter = ['severity', 'vulnerability_type', 'brand']
    search_fields = ['brand__name', 'detail', 'winning_competitor']
    readonly_fields = ['created_at']


@admin.register(NarrativeSnapshot)
class NarrativeSnapshotAdmin(admin.ModelAdmin):
    list_display = ['brand', 'snapshot_date', 'sampling_run', 'created_at']
    list_filter = ['brand', 'snapshot_date']
    readonly_fields = ['created_at']


@admin.register(NarrativeShift)
class NarrativeShiftAdmin(admin.ModelAdmin):
    list_display = ['brand', 'shift_type', 'direction', 'magnitude', 'created_at']
    list_filter = ['shift_type', 'direction', 'brand']
    readonly_fields = ['created_at']


@admin.register(CompetitiveAlert)
class CompetitiveAlertAdmin(admin.ModelAdmin):
    list_display = ['brand', 'alert_type', 'severity', 'title', 'is_read', 'is_dismissed', 'created_at']
    list_filter = ['severity', 'alert_type', 'is_read', 'is_dismissed', 'brand']
    search_fields = ['brand__name', 'title', 'description']
    readonly_fields = ['created_at']


@admin.register(CompetitorTrend)
class CompetitorTrendAdmin(admin.ModelAdmin):
    list_display = ['brand', 'competitor_name', 'share_of_voice', 'win_rate', 'influence_score', 'sov_delta', 'created_at']
    list_filter = ['brand', 'competitor_name']
    search_fields = ['brand__name', 'competitor_name']
    readonly_fields = ['created_at']


@admin.register(DimensionTrend)
class DimensionTrendAdmin(admin.ModelAdmin):
    list_display = ['brand', 'level', 'stage_name', 'dimension_name', 'normalized_score', 'delta', 'direction', 'created_at']
    list_filter = ['level', 'direction', 'brand']
    search_fields = ['brand__name', 'stage_name', 'dimension_name']
    readonly_fields = ['created_at']


@admin.register(CategoryBenchmark)
class CategoryBenchmarkAdmin(admin.ModelAdmin):
    list_display = ['industry', 'specific_category', 'level', 'stage_name', 'dimension_name', 'avg_score', 'median_score', 'sample_size', 'updated_at']
    list_filter = ['industry', 'level', 'specific_category']
    search_fields = ['industry', 'specific_category', 'stage_name', 'dimension_name']
    readonly_fields = ['updated_at']


@admin.register(RunSummary)
class RunSummaryAdmin(admin.ModelAdmin):
    list_display = ['brand', 'overall_score', 'overall_direction', 'total_signals', 'competitor_count', 'vulnerability_count', 'created_at']
    list_filter = ['overall_direction', 'brand']
    search_fields = ['brand__name', 'strongest_dimension', 'weakest_dimension']
    readonly_fields = ['created_at']
