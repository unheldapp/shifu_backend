"""
Competitor Analysis models.

Stores analysis results from analyzing existing AI responses for competitor mentions,
rankings, and share of voice metrics.
"""
from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from decimal import Decimal
import uuid


class CompetitorAnalysis(models.Model):
    """
    Analysis results for competitors in a sampling run.
    One per (sampling_run, competitor) pair.
    """
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    
    # Relationships
    sampling_run = models.ForeignKey(
        'sampling.SamplingRun',
        on_delete=models.CASCADE,
        related_name='competitor_analyses',
        help_text="The sampling run this analysis is based on"
    )
    competitor = models.ForeignKey(
        'decisionspace.CompetitorContext',
        on_delete=models.CASCADE,
        related_name='analyses',
        help_text="The competitor being analyzed"
    )
    brand = models.ForeignKey(
        'brand.Brand',
        on_delete=models.CASCADE,
        related_name='competitor_analyses',
        help_text="The brand being compared against"
    )
    decision_space = models.ForeignKey(
        'decisionspace.DecisionSpace',
        on_delete=models.CASCADE,
        related_name='competitor_analyses',
        help_text="The decision space context"
    )
    
    # Core Metrics
    mention_count = models.PositiveIntegerField(
        default=0,
        help_text="Number of responses where competitor is mentioned"
    )
    total_responses = models.PositiveIntegerField(
        default=0,
        help_text="Total number of responses analyzed"
    )
    share_of_voice = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
        help_text="Share of voice percentage (0-100)"
    )
    
    # Ranking Metrics
    ranked_above_brand = models.PositiveIntegerField(
        default=0,
        help_text="Number of times competitor appears before brand in responses"
    )
    ranked_below_brand = models.PositiveIntegerField(
        default=0,
        help_text="Number of times competitor appears after brand in responses"
    )
    win_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
        help_text="Percentage of times competitor wins/outranks brand (0-100)"
    )
    
    # Framing Metrics
    positive_mentions = models.PositiveIntegerField(default=0, help_text="Positive framing mentions")
    neutral_mentions = models.PositiveIntegerField(default=0, help_text="Neutral framing mentions")
    negative_mentions = models.PositiveIntegerField(default=0, help_text="Negative framing mentions")
    
    # Influence-like Score
    competitor_influence_score = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
        help_text="Calculated influence score for competitor (0-100)"
    )
    
    # Stage/Dimension Breakdown (JSON)
    stage_breakdown = models.JSONField(
        default=dict,
        blank=True,
        help_text="Mentions per stage: {stage_name: {mention_count, share_of_voice, win_rate}}"
    )
    dimension_breakdown = models.JSONField(
        default=dict,
        blank=True,
        help_text="Mentions per dimension: {dimension_name: {mention_count, share_of_voice}}"
    )
    
    # Sample Evidence
    sample_mentions = models.JSONField(
        default=list,
        blank=True,
        help_text="Sample response excerpts where competitor is mentioned"
    )
    
    # Metadata
    analysis_metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Additional analysis metadata (analysis method, confidence, etc.)"
    )
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        unique_together = [['sampling_run', 'competitor']]
        ordering = ['-competitor_influence_score', '-share_of_voice']
        indexes = [
            models.Index(fields=['sampling_run', 'competitor']),
            models.Index(fields=['brand', 'sampling_run']),
            models.Index(fields=['competitor_influence_score']),
            models.Index(fields=['share_of_voice']),
        ]
    
    def __str__(self):
        return f"{self.competitor.name} analysis for {self.brand.name} (Run: {self.sampling_run.id})"
    
    @property
    def mention_rate(self):
        """Calculate mention rate as percentage."""
        if self.total_responses == 0:
            return Decimal('0.00')
        return (Decimal(self.mention_count) / Decimal(self.total_responses)) * Decimal('100.00')
    
    @property
    def is_threat(self):
        """Check if competitor is a significant threat."""
        brand_sov = self.get_brand_share_of_voice()
        return (
            self.win_rate > Decimal('50.00') or
            self.share_of_voice > brand_sov or
            self.competitor_influence_score > Decimal('60.00')
        )
    
    def get_brand_share_of_voice(self):
        """Get brand's share of voice for comparison (from DecisionSignals)."""
        from app.framing.models import DecisionSignal
        brand_mentions = DecisionSignal.objects.filter(
            sampling_run=self.sampling_run,
            brand=self.brand,
            brand_mentioned__in=['mentioned', 'implicitly_referenced']
        ).count()
        if self.total_responses == 0:
            return Decimal('0.00')
        return (Decimal(brand_mentions) / Decimal(self.total_responses)) * Decimal('100.00')

