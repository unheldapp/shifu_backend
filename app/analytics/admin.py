from django.contrib import admin
from .models import PromptVulnerability, NarrativeSnapshot, NarrativeShift, CompetitiveAlert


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
