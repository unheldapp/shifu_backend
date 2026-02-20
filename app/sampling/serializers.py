from rest_framework import serializers
from .models import SamplingRun, SamplingPromptExecution
from app.decisionspace.serializers import DecisionSpaceListSerializer


class SamplingPromptExecutionSerializer(serializers.ModelSerializer):
    """Serializer for prompt execution details."""
    prompt_text = serializers.CharField(source='prompt.text', read_only=True)
    prompt_id = serializers.IntegerField(source='prompt.id', read_only=True)
    dimension_name = serializers.CharField(source='prompt.dimension.name', read_only=True)
    stage_name = serializers.CharField(source='prompt.dimension.stage.name', read_only=True)
    
    class Meta:
        model = SamplingPromptExecution
        fields = [
            'id', 'prompt', 'prompt_id', 'prompt_text',
            'dimension_name', 'stage_name',
            'status', 'tier', 'model', 'temperature',
            'response_text', 'tokens_used', 'prompt_tokens', 'completion_tokens',
            'estimated_cost', 'error_message', 'retry_count',
            'execution_context', 'started_at', 'completed_at',
            'created_at', 'updated_at'
        ]
        read_only_fields = [
            'id', 'status', 'response_text', 'tokens_used',
            'prompt_tokens', 'completion_tokens', 'estimated_cost',
            'error_message', 'retry_count', 'started_at', 'completed_at',
            'created_at', 'updated_at'
        ]


class SamplingRunListSerializer(serializers.ModelSerializer):
    """Lightweight serializer for list views."""
    decision_space_info = DecisionSpaceListSerializer(source='decision_space', read_only=True)
    created_by_username = serializers.CharField(source='created_by.username', read_only=True)
    success_rate = serializers.FloatField(read_only=True)
    influence_score = serializers.SerializerMethodField()

    class Meta:
        model = SamplingRun
        fields = [
            'id', 'decision_space', 'decision_space_info',
            'decision_space_version', 'run_type', 'status',
            'total_prompts', 'completed_prompts', 'failed_prompts',
            'success_rate', 'tier_a_count', 'tier_b_count',
            'total_tokens', 'estimated_cost', 'influence_score',
            'started_at', 'completed_at', 'created_by_username',
            'created_at', 'updated_at'
        ]

    def get_influence_score(self, obj):
        try:
            from app.influence.models import InfluenceScore
            score = InfluenceScore.objects.filter(
                sampling_run=obj, level='overall'
            ).first()
            if score:
                return float(score.normalized_score)
        except Exception:
            pass
        return None


class SamplingRunDetailSerializer(serializers.ModelSerializer):
    """Full serializer for sampling run with executions."""
    decision_space_info = DecisionSpaceListSerializer(source='decision_space', read_only=True)
    created_by_username = serializers.CharField(source='created_by.username', read_only=True)
    executions = SamplingPromptExecutionSerializer(many=True, read_only=True)
    success_rate = serializers.FloatField(read_only=True)
    influence_score = serializers.SerializerMethodField()

    class Meta:
        model = SamplingRun
        fields = [
            'id', 'decision_space', 'decision_space_info',
            'decision_space_version', 'run_type', 'status',
            'total_prompts', 'completed_prompts', 'failed_prompts',
            'success_rate', 'tier_a_count', 'tier_b_count',
            'total_tokens', 'estimated_cost',
            'metadata', 'error_message', 'influence_score',
            'executions', 'started_at', 'completed_at',
            'created_by_username', 'created_at', 'updated_at'
        ]

    def get_influence_score(self, obj):
        try:
            from app.influence.models import InfluenceScore
            score = InfluenceScore.objects.filter(
                sampling_run=obj, level='overall'
            ).first()
            if score:
                return float(score.normalized_score)
        except Exception:
            pass
        return None


class SamplingRunCreateSerializer(serializers.ModelSerializer):
    """Serializer for creating a new sampling run."""
    
    class Meta:
        model = SamplingRun
        fields = ['decision_space', 'run_type', 'metadata']
    
    def create(self, validated_data):
        """Create sampling run using service."""
        from .services import SamplingService
        
        service = SamplingService()
        run = service.create_sampling_run(
            decision_space=validated_data['decision_space'],
            run_type=validated_data.get('run_type', 'manual'),
            created_by=self.context['request'].user if self.context.get('request') else None,
            metadata=validated_data.get('metadata', {})
        )
        return run


