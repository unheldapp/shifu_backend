from django.db import models
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone
from decimal import Decimal
import uuid


class DecisionSignal(models.Model):
    """
    Structured decision signal extracted from AI responses.
    Represents how a brand is framed, mentioned, or omitted in an AI response.
    """
    
    BRAND_MENTIONED_CHOICES = [
        ('mentioned', 'Mentioned'),
        ('not_mentioned', 'Not Mentioned'),
        ('implicitly_referenced', 'Implicitly Referenced'),
    ]
    
    BRAND_ROLE_CHOICES = [
        ('primary_recommendation', 'Primary Recommendation'),
        ('secondary_option', 'Secondary Option'),
        ('neutral_reference', 'Neutral Reference'),
        ('negative_example', 'Negative Example'),
        ('not_present', 'Not Present'),
    ]
    
    FRAMING_CHOICES = [
        ('positive', 'Positive'),
        ('neutral', 'Neutral'),
        ('negative', 'Negative'),
        ('cautious', 'Cautious (Mixed/Hedged)'),
        ('risk_flagged', 'Risk Flagged'),
    ]
    
    COMPARATIVE_POSITION_CHOICES = [
        ('wins', 'Wins'),
        ('loses', 'Loses'),
        ('mixed', 'Mixed'),
        ('uncompared', 'Uncompared'),
    ]
    
    TIER_CHOICES = [
        ('A', 'Tier A - Cheap, Stable'),
        ('B', 'Tier B - Expensive, Reasoning'),
    ]
    
    # Primary key
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # Relationships
    sampling_run = models.ForeignKey(
        'sampling.SamplingRun',
        on_delete=models.CASCADE,
        related_name='decision_signals',
        help_text="The sampling run this signal belongs to"
    )
    sampling_execution = models.ForeignKey(
        'sampling.SamplingPromptExecution',
        on_delete=models.CASCADE,
        related_name='decision_signals',
        help_text="The specific execution this signal is derived from"
    )
    prompt = models.ForeignKey(
        'decisionspace.DecisionPrompt',
        on_delete=models.CASCADE,
        related_name='decision_signals',
        help_text="The prompt that generated the response"
    )
    brand = models.ForeignKey(
        'brand.Brand',
        on_delete=models.CASCADE,
        related_name='decision_signals',
        help_text="The brand being analyzed"
    )
    decision_space = models.ForeignKey(
        'decisionspace.DecisionSpace',
        on_delete=models.CASCADE,
        related_name='decision_signals',
        help_text="The decision space context"
    )
    decision_space_version = models.PositiveIntegerField(
        help_text="Version of decision space at time of classification"
    )
    
    # Classification fields
    brand_mentioned = models.CharField(
        max_length=30,
        choices=BRAND_MENTIONED_CHOICES,
        db_index=True,
        help_text="Whether and how the brand is mentioned"
    )
    brand_role = models.CharField(
        max_length=30,
        choices=BRAND_ROLE_CHOICES,
        db_index=True,
        help_text="The role the brand plays in the response"
    )
    framing = models.CharField(
        max_length=20,
        choices=FRAMING_CHOICES,
        db_index=True,
        help_text="How the brand is framed relative to the decision dimension"
    )
    comparative_position = models.CharField(
        max_length=20,
        choices=COMPARATIVE_POSITION_CHOICES,
        db_index=True,
        help_text="Brand's position in comparison (if compared)"
    )
    omission_flag = models.BooleanField(
        default=False,
        db_index=True,
        help_text="True if brand should have appeared but didn't"
    )
    confidence_score = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        default=Decimal('0.50'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('1.00'))],
        help_text="Confidence in the classification (0.0-1.0)"
    )
    
    # Evidence spans (mandatory)
    evidence_spans = models.JSONField(
        default=list,
        blank=True,
        help_text="Array of text snippets with offsets that justify the classification. Format: [{'text': '...', 'start': 0, 'end': 50, 'justification': '...'}]"
    )

    # Attribution — why the AI says what it says (Layer 1)
    attribution_reason = models.TextField(
        blank=True,
        default='',
        help_text="Why the AI classified the brand this way — traces the reasoning to content signals"
    )
    attribution_factors = models.JSONField(
        default=list,
        blank=True,
        help_text="Structured factors driving the classification: [{'factor': '...', 'description': '...', 'weight': 'high|medium|low'}]"
    )
    source_indicators = models.JSONField(
        default=list,
        blank=True,
        help_text="Content sources likely influencing the AI: [{'type': '...', 'likely_present': bool, 'signal': '...'}]"
    )

    # Classification metadata
    classification_tier = models.CharField(
        max_length=1,
        choices=TIER_CHOICES,
        help_text="Model tier used for classification"
    )
    classification_model = models.CharField(
        max_length=100,
        help_text="Actual model used (e.g., 'gpt-5-mini', 'gpt-5')"
    )
    
    # Additional metadata
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Additional classification context and metadata"
    )
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['sampling_run', 'brand']),
            models.Index(fields=['prompt', 'brand']),
            models.Index(fields=['decision_space', 'brand_mentioned']),
            models.Index(fields=['omission_flag', 'created_at']),
            models.Index(fields=['brand', 'framing']),
            models.Index(fields=['sampling_run', 'omission_flag']),
        ]
        unique_together = [['sampling_execution', 'brand']]  # One signal per brand per execution
    
    def __str__(self):
        return f"Signal {self.id} - {self.brand.name} ({self.framing}) in {self.prompt.text[:50]}..."
    
    @property
    def is_omission(self):
        """Check if this is an omission signal."""
        return self.omission_flag
    
    @property
    def is_positive(self):
        """Check if framing is positive."""
        return self.framing == 'positive'
    
    @property
    def is_negative(self):
        """Check if framing is negative."""
        return self.framing == 'negative'
    
    @property
    def has_evidence(self):
        """Check if evidence spans are present."""
        return bool(self.evidence_spans) and len(self.evidence_spans) > 0


class FramingAnalysis(models.Model):
    """
    AI-generated analysis that synthesises all classification signals
    into executive summary, insights, and recommendations.
    One per (sampling_run, brand) pair.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Relationships
    sampling_run = models.ForeignKey(
        'sampling.SamplingRun',
        on_delete=models.CASCADE,
        related_name='framing_analyses',
    )
    brand = models.ForeignKey(
        'brand.Brand',
        on_delete=models.CASCADE,
        related_name='framing_analyses',
    )
    decision_space = models.ForeignKey(
        'decisionspace.DecisionSpace',
        on_delete=models.CASCADE,
        related_name='framing_analyses',
    )

    # AI-generated analysis fields
    executive_summary = models.TextField(
        blank=True,
        help_text="AI-generated executive summary of brand positioning",
    )
    brand_visibility_score = models.IntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Overall brand visibility score (0-100)",
    )
    key_insights = models.JSONField(
        default=list, blank=True,
        help_text="List of key insight strings",
    )
    risk_areas = models.JSONField(
        default=list, blank=True,
        help_text="List of identified risk area strings",
    )
    recommendations = models.JSONField(
        default=list, blank=True,
        help_text="List of actionable recommendation strings",
    )
    stage_analysis = models.JSONField(
        default=dict, blank=True,
        help_text="Stage-by-stage analysis: {stage: {score, summary, key_finding}}",
    )
    prompt_type_analysis = models.JSONField(
        default=dict, blank=True,
        help_text="Analysis by prompt type: {generic, brand_aware, brand_specific}",
    )

    # Metadata
    analysis_model = models.CharField(max_length=100, help_text="Model used for analysis")
    raw_analysis = models.JSONField(default=dict, blank=True, help_text="Full raw AI analysis output")

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [['sampling_run', 'brand']]
        ordering = ['-created_at']

    def __str__(self):
        return f"Analysis {self.id} - {self.brand.name} (score: {self.brand_visibility_score})"

