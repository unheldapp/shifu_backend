from django.contrib import admin
from .models import DecisionSignal


@admin.register(DecisionSignal)
class DecisionSignalAdmin(admin.ModelAdmin):
    list_display = [
        'id', 'brand', 'prompt_preview', 'brand_mentioned', 'brand_role',
        'framing', 'omission_flag', 'confidence_score', 'classification_tier',
        'created_at'
    ]
    list_filter = [
        'brand_mentioned', 'brand_role', 'framing', 'comparative_position',
        'omission_flag', 'classification_tier', 'decision_space', 'created_at'
    ]
    search_fields = [
        'id', 'brand__name', 'prompt__text', 'sampling_run__id'
    ]
    readonly_fields = [
        'id', 'sampling_run', 'sampling_execution', 'prompt', 'brand',
        'decision_space', 'decision_space_version',
        'brand_mentioned', 'brand_role', 'framing',
        'comparative_position', 'omission_flag', 'confidence_score',
        'evidence_spans', 'classification_tier', 'classification_model',
        'metadata', 'created_at', 'updated_at',
        'evidence_spans_display'
    ]
    fieldsets = (
        ('Basic Information', {
            'fields': ('id', 'brand', 'prompt', 'decision_space', 'decision_space_version')
        }),
        ('Sampling Context', {
            'fields': ('sampling_run', 'sampling_execution')
        }),
        ('Classification Results', {
            'fields': (
                'brand_mentioned', 'brand_role', 'framing',
                'comparative_position', 'omission_flag', 'confidence_score'
            )
        }),
        ('Evidence', {
            'fields': ('evidence_spans_display', 'evidence_spans')
        }),
        ('Classification Metadata', {
            'fields': ('classification_tier', 'classification_model', 'metadata')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at')
        }),
    )
    
    def prompt_preview(self, obj):
        """Show truncated prompt text."""
        text = obj.prompt.text
        return text[:80] + '...' if len(text) > 80 else text
    prompt_preview.short_description = 'Prompt'
    
    def evidence_spans_display(self, obj):
        """Display evidence spans in a readable format."""
        if not obj.evidence_spans:
            return "No evidence spans"
        
        display = []
        for i, span in enumerate(obj.evidence_spans[:5], 1):  # Show first 5
            text = span.get('text', '')[:100]
            justification = span.get('justification', '')
            display.append(f"{i}. \"{text}...\" - {justification}")
        
        if len(obj.evidence_spans) > 5:
            display.append(f"... and {len(obj.evidence_spans) - 5} more")
        
        return "\n".join(display)
    evidence_spans_display.short_description = 'Evidence Spans'


