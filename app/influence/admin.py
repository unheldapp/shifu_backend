from django.contrib import admin
from .models import InfluenceScore, InfluenceDriver


@admin.register(InfluenceScore)
class InfluenceScoreAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'brand', 'level', 'level_ref_name', 'normalized_score',
        'direction', 'delta', 'signal_count', 'created_at'
    ]
    list_filter = [
        'level', 'direction', 'brand', 'created_at'
    ]
    search_fields = [
        'level_ref_name', 'brand__name', 'sampling_run__id'
    ]
    readonly_fields = [
        'id', 'sampling_run', 'brand', 'decision_space',
        'decision_space_version', 'level', 'level_ref_id', 'level_ref_name',
        'parent_ref_id', 'score', 'normalized_score', 'direction',
        'previous_score', 'delta', 'confidence_band_low', 'confidence_band_high',
        'signal_count', 'weight_used', 'metadata', 'created_at'
    ]


@admin.register(InfluenceDriver)
class InfluenceDriverAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'influence_score', 'framing', 'brand_role',
        'raw_contribution', 'weighted_contribution', 'omission_flag'
    ]
    list_filter = [
        'framing', 'brand_role', 'brand_mentioned', 'omission_flag'
    ]
    search_fields = [
        'prompt_text', 'stage_name', 'dimension_name'
    ]
    readonly_fields = [
        'id', 'influence_score', 'signal', 'raw_contribution',
        'weighted_contribution', 'framing', 'brand_role', 'brand_mentioned',
        'omission_flag', 'confidence_score', 'evidence_spans',
        'prompt_text', 'stage_name', 'dimension_name', 'created_at'
    ]


