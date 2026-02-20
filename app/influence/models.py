from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from decimal import Decimal
import uuid


class InfluenceScore(models.Model):
    """
    Decision-weighted influence score at a specific level of the hierarchy.
    Computed deterministically from DecisionSignals — no LLM involved.

    Hierarchy: prompt → dimension → stage → overall (brand)
    One record per (sampling_run, brand, level, level_ref_id).
    """

    LEVEL_CHOICES = [
        ('prompt', 'Prompt Level'),
        ('dimension', 'Dimension Level'),
        ('stage', 'Stage Level'),
        ('overall', 'Brand Overall'),
    ]

    DIRECTION_CHOICES = [
        ('up', 'Improving'),
        ('down', 'Declining'),
        ('stable', 'Stable'),
        ('new', 'New (no previous data)'),
    ]

    # Primary key
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Context
    sampling_run = models.ForeignKey(
        'sampling.SamplingRun',
        on_delete=models.CASCADE,
        related_name='influence_scores',
        help_text="The sampling run these scores belong to"
    )
    brand = models.ForeignKey(
        'brand.Brand',
        on_delete=models.CASCADE,
        related_name='influence_scores',
        help_text="The brand being scored"
    )
    decision_space = models.ForeignKey(
        'decisionspace.DecisionSpace',
        on_delete=models.CASCADE,
        related_name='influence_scores',
        help_text="The decision space context"
    )
    decision_space_version = models.PositiveIntegerField(
        help_text="Version of decision space at time of computation"
    )

    # Level & entity reference
    level = models.CharField(
        max_length=20,
        choices=LEVEL_CHOICES,
        db_index=True,
        help_text="Hierarchy level: prompt, dimension, stage, or overall"
    )
    level_ref_id = models.CharField(
        max_length=255,
        help_text="ID of the entity at this level (UUID or 'overall')"
    )
    level_ref_name = models.CharField(
        max_length=255,
        help_text="Display name of the entity (e.g. stage name, dimension name)"
    )
    parent_ref_id = models.CharField(
        max_length=255,
        blank=True,
        default='',
        help_text="ID of the parent entity (dimension→stage, prompt→dimension)"
    )

    # Scores
    score = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        default=Decimal('0.0000'),
        help_text="Raw influence score (-1.0 to +1.0)"
    )
    normalized_score = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('50.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
        help_text="Display-ready score normalized to 0-100"
    )

    # Trend vs previous run
    direction = models.CharField(
        max_length=10,
        choices=DIRECTION_CHOICES,
        default='new',
        help_text="Trend direction compared to previous run"
    )
    previous_score = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Score from the previous run (for delta)"
    )
    delta = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        null=True,
        blank=True,
        help_text="Change from previous run (current - previous)"
    )

    # Confidence band (variance-derived)
    confidence_band_low = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text="Lower bound of confidence band (normalized 0-100)"
    )
    confidence_band_high = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('100.00'),
        help_text="Upper bound of confidence band (normalized 0-100)"
    )

    # Signal info
    signal_count = models.PositiveIntegerField(
        default=0,
        help_text="Number of signals contributing to this score"
    )
    weight_used = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        default=Decimal('1.0000'),
        help_text="Weight applied at this level (dimension weight or stage weight)"
    )

    # Metadata
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Additional score details (breakdown, component scores, etc.)"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [['sampling_run', 'brand', 'level', 'level_ref_id']]
        ordering = ['level', '-normalized_score']
        indexes = [
            models.Index(fields=['brand', 'level', 'created_at']),
            models.Index(fields=['sampling_run', 'brand', 'level']),
            models.Index(fields=['sampling_run', 'level']),
            models.Index(fields=['brand', 'created_at']),
        ]
        verbose_name = 'Influence Score'
        verbose_name_plural = 'Influence Scores'

    def __str__(self):
        arrow = {'up': '↑', 'down': '↓', 'stable': '→', 'new': '●'}.get(self.direction, '?')
        return f"{self.level_ref_name} ({self.level}) = {self.normalized_score} {arrow}"

    @property
    def is_positive(self):
        return self.score > Decimal('0.05')

    @property
    def is_negative(self):
        return self.score < Decimal('-0.05')

    @property
    def score_color(self):
        """Return a CSS-friendly color class based on normalized score."""
        ns = float(self.normalized_score)
        if ns >= 65:
            return 'positive'
        elif ns <= 35:
            return 'negative'
        return 'neutral'


class InfluenceDriver(models.Model):
    """
    Links an InfluenceScore to the DecisionSignal(s) that drive it.
    Stores the per-signal contribution and denormalized fields for fast access.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    influence_score = models.ForeignKey(
        InfluenceScore,
        on_delete=models.CASCADE,
        related_name='drivers',
        help_text="The score this driver contributes to"
    )
    signal = models.ForeignKey(
        'framing.DecisionSignal',
        on_delete=models.CASCADE,
        related_name='influence_contributions',
        help_text="The decision signal driving this score"
    )

    # Contribution
    raw_contribution = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        help_text="Raw contribution before weighting (-1.0 to +1.0)"
    )
    weighted_contribution = models.DecimalField(
        max_digits=6,
        decimal_places=4,
        help_text="Contribution after dimension/stage weighting"
    )

    # Denormalized signal details (for fast reads without joins)
    framing = models.CharField(max_length=20, help_text="Framing from signal")
    brand_role = models.CharField(max_length=30, help_text="Brand role from signal")
    brand_mentioned = models.CharField(max_length=30, help_text="Brand mention status")
    omission_flag = models.BooleanField(default=False, help_text="Omission flag from signal")
    confidence_score = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        default=Decimal('0.50'),
        help_text="Confidence from signal"
    )

    # Evidence (from signal)
    evidence_spans = models.JSONField(
        default=list,
        blank=True,
        help_text="Evidence spans from the signal"
    )

    # Context
    prompt_text = models.TextField(
        blank=True,
        help_text="The prompt text (denormalized for display)"
    )
    stage_name = models.CharField(
        max_length=100,
        blank=True,
        help_text="Stage name (denormalized)"
    )
    dimension_name = models.CharField(
        max_length=255,
        blank=True,
        help_text="Dimension name (denormalized)"
    )

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [['influence_score', 'signal']]
        ordering = ['-weighted_contribution']
        indexes = [
            models.Index(fields=['influence_score', '-weighted_contribution']),
        ]
        verbose_name = 'Influence Driver'
        verbose_name_plural = 'Influence Drivers'

    def __str__(self):
        sign = '+' if self.weighted_contribution >= 0 else ''
        return f"{sign}{self.weighted_contribution:.4f} — {self.framing} ({self.brand_role})"

    @property
    def is_positive(self):
        return self.weighted_contribution > Decimal('0')

    @property
    def is_negative(self):
        return self.weighted_contribution < Decimal('0')


