from rest_framework import serializers
from .models import ActionPlan, ActionRecommendation, ActionEvidence


class ActionEvidenceSerializer(serializers.ModelSerializer):
    class Meta:
        model = ActionEvidence
        fields = [
            'id', 'signal', 'influence_driver',
            'prompt_text', 'response_excerpt', 'evidence_text',
            'framing', 'brand_role', 'brand_mentioned',
            'omission_flag', 'confidence_score', 'relevance_note',
            'created_at',
        ]
        read_only_fields = fields


class ActionRecommendationListSerializer(serializers.ModelSerializer):
    """Lightweight list serializer."""
    urgency_color = serializers.CharField(read_only=True)
    action_type_label = serializers.CharField(read_only=True)
    effort_label = serializers.CharField(read_only=True)

    class Meta:
        model = ActionRecommendation
        fields = [
            'id', 'action_plan', 'action_type', 'action_type_label',
            'trigger_type', 'title', 'description', 'rationale',
            'expected_impact', 'decision_stage', 'decision_dimension',
            'dimension_weight', 'impact_score', 'urgency', 'urgency_color',
            'effort', 'effort_label', 'confidence', 'priority_score',
            'current_influence_score', 'expected_influence_shift',
            'status', 'evidence_count', 'evidence_summary',
            'created_at',
        ]
        read_only_fields = fields


class ActionRecommendationDetailSerializer(serializers.ModelSerializer):
    """Full serializer with nested evidence."""
    evidence = ActionEvidenceSerializer(many=True, read_only=True)
    urgency_color = serializers.CharField(read_only=True)
    action_type_label = serializers.CharField(read_only=True)
    effort_label = serializers.CharField(read_only=True)

    class Meta:
        model = ActionRecommendation
        fields = [
            'id', 'action_plan', 'action_type', 'action_type_label',
            'trigger_type', 'title', 'description', 'rationale',
            'expected_impact', 'decision_stage', 'decision_dimension',
            'dimension_weight', 'impact_score', 'urgency', 'urgency_color',
            'effort', 'effort_label', 'confidence', 'priority_score',
            'current_influence_score', 'expected_influence_shift',
            'status', 'evidence_count', 'evidence_summary',
            'metadata', 'evidence',
            'created_at', 'updated_at',
        ]
        read_only_fields = fields


class ActionPlanListSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True)

    class Meta:
        model = ActionPlan
        fields = [
            'id', 'sampling_run', 'brand', 'brand_name',
            'executive_brief', 'brand_influence_score',
            'total_actions', 'critical_count', 'high_count',
            'medium_count', 'low_count',
            'generation_model', 'generation_cost_usd',
            'created_at',
        ]
        read_only_fields = fields


class ActionPlanDetailSerializer(serializers.ModelSerializer):
    brand_name = serializers.CharField(source='brand.name', read_only=True)
    actions = ActionRecommendationListSerializer(many=True, read_only=True)

    class Meta:
        model = ActionPlan
        fields = [
            'id', 'sampling_run', 'brand', 'brand_name',
            'decision_space', 'executive_brief', 'brand_influence_score',
            'total_actions', 'critical_count', 'high_count',
            'medium_count', 'low_count',
            'generation_model', 'generation_cost_usd', 'metadata',
            'actions',
            'created_at', 'updated_at',
        ]
        read_only_fields = fields


