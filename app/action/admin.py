from django.contrib import admin
from .models import ActionPlan, ActionRecommendation, ActionEvidence


class ActionRecommendationInline(admin.TabularInline):
    model = ActionRecommendation
    extra = 0
    fields = [
        'title', 'action_type', 'trigger_type', 'urgency',
        'effort', 'priority_score', 'status'
    ]
    readonly_fields = fields


@admin.register(ActionPlan)
class ActionPlanAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'brand', 'sampling_run', 'brand_influence_score',
        'total_actions', 'critical_count', 'high_count', 'created_at'
    ]
    list_filter = ['brand', 'created_at']
    search_fields = ['brand__name', 'executive_brief']
    readonly_fields = [
        'id', 'sampling_run', 'brand', 'decision_space',
        'executive_brief', 'brand_influence_score',
        'total_actions', 'critical_count', 'high_count',
        'medium_count', 'low_count',
        'generation_model', 'generation_cost_usd', 'metadata',
        'created_at', 'updated_at'
    ]
    inlines = [ActionRecommendationInline]


class ActionEvidenceInline(admin.TabularInline):
    model = ActionEvidence
    extra = 0
    fields = ['signal', 'framing', 'brand_role', 'omission_flag', 'evidence_text']
    readonly_fields = fields


@admin.register(ActionRecommendation)
class ActionRecommendationAdmin(admin.ModelAdmin):
    list_display = [
        'title', 'action_type', 'trigger_type', 'urgency',
        'effort', 'priority_score', 'confidence', 'status', 'created_at'
    ]
    list_filter = [
        'action_type', 'trigger_type', 'urgency', 'effort', 'status'
    ]
    search_fields = ['title', 'description', 'decision_stage', 'decision_dimension']
    readonly_fields = [
        'id', 'action_plan', 'action_type', 'trigger_type',
        'title', 'description', 'rationale', 'expected_impact',
        'decision_stage', 'decision_dimension', 'dimension_weight',
        'impact_score', 'urgency', 'effort', 'confidence', 'priority_score',
        'current_influence_score', 'expected_influence_shift',
        'evidence_count', 'evidence_summary', 'metadata',
        'created_at', 'updated_at'
    ]
    inlines = [ActionEvidenceInline]


@admin.register(ActionEvidence)
class ActionEvidenceAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'action', 'framing', 'brand_role',
        'omission_flag', 'confidence_score'
    ]
    list_filter = ['framing', 'brand_role', 'omission_flag']
    search_fields = ['prompt_text', 'evidence_text']
    readonly_fields = [
        'id', 'action', 'signal', 'influence_driver',
        'prompt_text', 'response_excerpt', 'evidence_text',
        'framing', 'brand_role', 'brand_mentioned', 'omission_flag',
        'confidence_score', 'relevance_note', 'created_at'
    ]


