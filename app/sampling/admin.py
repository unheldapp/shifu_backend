from django.contrib import admin
from .models import SamplingRun, SamplingPromptExecution


@admin.register(SamplingRun)
class SamplingRunAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'decision_space', 'decision_space_version', 'run_type',
        'status', 'total_prompts', 'completed_prompts', 'failed_prompts',
        'success_rate_display', 'estimated_cost', 'created_at'
    ]
    list_filter = ['run_type', 'status', 'decision_space_version', 'created_at']
    search_fields = ['id', 'decision_space__brand__name', 'error_message']
    readonly_fields = [
        'id', 'created_at', 'updated_at', 'started_at', 'completed_at',
        'total_prompts', 'completed_prompts', 'failed_prompts',
        'tier_a_count', 'tier_b_count', 'total_tokens', 'estimated_cost',
        'success_rate_display'
    ]
    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'decision_space', 'decision_space_version', 'run_type', 'status')
        }),
        ('Execution Details', {
            'fields': ('started_at', 'completed_at', 'created_by')
        }),
        ('Statistics', {
            'fields': (
                'total_prompts', 'completed_prompts', 'failed_prompts',
                'success_rate_display', 'tier_a_count', 'tier_b_count'
            )
        }),
        ('Cost Tracking', {
            'fields': ('total_tokens', 'estimated_cost')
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


@admin.register(SamplingPromptExecution)
class SamplingPromptExecutionAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'sampling_run', 'prompt_preview', 'tier', 'model',
        'status', 'tokens_used', 'estimated_cost', 'created_at'
    ]
    list_filter = ['status', 'tier', 'model', 'sampling_run', 'created_at']
    search_fields = ['id', 'prompt__text', 'response_text', 'error_message']
    readonly_fields = [
        'id', 'status', 'response_text', 'tokens_used',
        'prompt_tokens', 'completion_tokens', 'estimated_cost',
        'error_message', 'retry_count', 'started_at', 'completed_at',
        'created_at', 'updated_at'
    ]
    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'sampling_run', 'prompt', 'status')
        }),
        ('Execution Details', {
            'fields': ('tier', 'model', 'temperature', 'execution_context')
        }),
        ('Response Data', {
            'fields': ('response_text',)
        }),
        ('Token Usage', {
            'fields': ('tokens_used', 'prompt_tokens', 'completion_tokens')
        }),
        ('Cost', {
            'fields': ('estimated_cost',)
        }),
        ('Error Handling', {
            'fields': ('error_message', 'retry_count', 'max_retries')
        }),
        ('Timestamps', {
            'fields': ('started_at', 'completed_at', 'created_at', 'updated_at')
        }),
    )
    
    def prompt_preview(self, obj):
        return obj.prompt.text[:100] + '...' if len(obj.prompt.text) > 100 else obj.prompt.text
    prompt_preview.short_description = 'Prompt'


