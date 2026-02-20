from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from decimal import Decimal


class PromptVulnerability(models.Model):
    VULNERABILITY_TYPE_CHOICES = [
        ('omission', 'Brand Omitted'),
        ('negative_framing', 'Negative Framing'),
        ('competitor_preferred', 'Competitor Preferred'),
        ('low_position', 'Low Recommendation Position'),
        ('feature_gap', 'Feature Gap'),
    ]
    SEVERITY_CHOICES = [
        ('critical', 'Critical'),
        ('high', 'High'),
        ('medium', 'Medium'),
        ('low', 'Low'),
    ]

    brand = models.ForeignKey('brand.Brand', on_delete=models.CASCADE, related_name='vulnerabilities')
    sampling_run = models.ForeignKey('sampling.SamplingRun', on_delete=models.CASCADE, related_name='vulnerabilities')
    prompt = models.ForeignKey('decisionspace.DecisionPrompt', on_delete=models.CASCADE, related_name='vulnerabilities')
    vulnerability_type = models.CharField(max_length=30, choices=VULNERABILITY_TYPE_CHOICES)
    severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES)
    winning_competitor = models.CharField(max_length=255, blank=True, default='')
    dimension = models.ForeignKey('decisionspace.DecisionDimension', on_delete=models.SET_NULL, null=True, blank=True, related_name='vulnerabilities')
    stage = models.ForeignKey('decisionspace.DecisionStage', on_delete=models.SET_NULL, null=True, blank=True, related_name='vulnerabilities')
    detail = models.TextField()
    business_impact_score = models.FloatField(default=0.0)
    evidence = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-business_impact_score']
        indexes = [
            models.Index(fields=['brand', 'severity']),
            models.Index(fields=['brand', 'sampling_run']),
            models.Index(fields=['brand', 'vulnerability_type']),
        ]

    def __str__(self):
        return f"{self.brand.name} - {self.vulnerability_type} ({self.severity})"


class NarrativeSnapshot(models.Model):
    brand = models.ForeignKey('brand.Brand', on_delete=models.CASCADE, related_name='narrative_snapshots')
    sampling_run = models.ForeignKey('sampling.SamplingRun', on_delete=models.CASCADE, related_name='narrative_snapshots')
    snapshot_date = models.DateField()
    themes = models.JSONField(default=list, blank=True)
    brand_positioning = models.JSONField(default=dict, blank=True)
    sentiment_distribution = models.JSONField(default=dict, blank=True)
    share_of_voice = models.JSONField(default=dict, blank=True)
    top_features = models.JSONField(default=dict, blank=True)
    top_competitors = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-snapshot_date']
        indexes = [
            models.Index(fields=['brand', 'snapshot_date']),
            models.Index(fields=['brand', 'sampling_run']),
        ]

    def __str__(self):
        return f"{self.brand.name} narrative - {self.snapshot_date}"


class NarrativeShift(models.Model):
    SHIFT_TYPE_CHOICES = [
        ('sov_change', 'Share of Voice Change'),
        ('sentiment_shift', 'Sentiment Shift'),
        ('new_theme', 'New Theme Emerged'),
        ('lost_theme', 'Theme Disappeared'),
        ('position_change', 'Position Change'),
        ('feature_change', 'Feature Association Change'),
    ]
    DIRECTION_CHOICES = [
        ('positive', 'Positive'),
        ('negative', 'Negative'),
        ('neutral', 'Neutral'),
    ]

    brand = models.ForeignKey('brand.Brand', on_delete=models.CASCADE, related_name='narrative_shifts')
    from_snapshot = models.ForeignKey(NarrativeSnapshot, on_delete=models.CASCADE, related_name='shifts_from')
    to_snapshot = models.ForeignKey(NarrativeSnapshot, on_delete=models.CASCADE, related_name='shifts_to')
    shift_type = models.CharField(max_length=20, choices=SHIFT_TYPE_CHOICES)
    description = models.TextField()
    magnitude = models.FloatField(default=0.0)
    direction = models.CharField(max_length=10, choices=DIRECTION_CHOICES)
    details = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-magnitude']

    def __str__(self):
        return f"{self.brand.name} - {self.shift_type} ({self.direction})"


class CompetitiveAlert(models.Model):
    ALERT_TYPE_CHOICES = [
        ('sov_spike', 'Competitor SOV Spike'),
        ('sov_drop', 'Brand SOV Drop'),
        ('new_competitor', 'New Competitor Appeared'),
        ('sentiment_drop', 'Sentiment Dropped'),
        ('omission_increase', 'Omission Rate Increased'),
        ('position_lost', 'Recommendation Position Lost'),
        ('vulnerability_critical', 'Critical Vulnerability Found'),
    ]
    SEVERITY_CHOICES = [
        ('critical', 'Critical'),
        ('warning', 'Warning'),
        ('info', 'Info'),
    ]

    brand = models.ForeignKey('brand.Brand', on_delete=models.CASCADE, related_name='competitive_alerts')
    alert_type = models.CharField(max_length=25, choices=ALERT_TYPE_CHOICES)
    severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES)
    title = models.CharField(max_length=255)
    description = models.TextField()
    related_competitor = models.CharField(max_length=255, blank=True, default='')
    metric_before = models.FloatField(null=True, blank=True)
    metric_after = models.FloatField(null=True, blank=True)
    metric_change = models.FloatField(null=True, blank=True)
    sampling_run = models.ForeignKey('sampling.SamplingRun', on_delete=models.SET_NULL, null=True, blank=True, related_name='competitive_alerts')
    is_read = models.BooleanField(default=False)
    is_dismissed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['brand', 'is_read']),
            models.Index(fields=['brand', 'alert_type']),
            models.Index(fields=['brand', 'severity', 'created_at']),
        ]

    def __str__(self):
        return f"{self.brand.name} - {self.title} ({self.severity})"


class CompetitorTrend(models.Model):
    """
    One record per (brand, competitor_name, sampling_run).
    Time-series of competitor metrics for fast trend queries.
    """
    brand = models.ForeignKey('brand.Brand', on_delete=models.CASCADE, related_name='competitor_trends')
    competitor_name = models.CharField(max_length=255)
    sampling_run = models.ForeignKey('sampling.SamplingRun', on_delete=models.CASCADE, related_name='competitor_trends')
    # Core metrics (snapshot from CompetitorAnalysis)
    share_of_voice = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    brand_share_of_voice = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    win_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    mention_rate = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    influence_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    # Sentiment breakdown
    positive_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    negative_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    neutral_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    # Deltas from previous run
    sov_delta = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    win_rate_delta = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    influence_delta = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    # Rich data
    stage_breakdown = models.JSONField(default=dict, blank=True)
    sample_contexts = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [['brand', 'competitor_name', 'sampling_run']]
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['brand', 'competitor_name', 'created_at']),
            models.Index(fields=['brand', 'sampling_run']),
        ]

    def __str__(self):
        return f"{self.competitor_name} trend for {self.brand.name} (SOV: {self.share_of_voice}%)"


class DimensionTrend(models.Model):
    """
    One record per (brand, stage, dimension, sampling_run).
    Time-series of influence scores at dimension/stage/overall levels.
    """
    LEVEL_CHOICES = [
        ('dimension', 'Dimension'),
        ('stage', 'Stage'),
        ('overall', 'Overall'),
    ]
    DIRECTION_CHOICES = [
        ('up', 'Improving'),
        ('down', 'Declining'),
        ('stable', 'Stable'),
        ('new', 'New'),
    ]

    brand = models.ForeignKey('brand.Brand', on_delete=models.CASCADE, related_name='dimension_trends')
    sampling_run = models.ForeignKey('sampling.SamplingRun', on_delete=models.CASCADE, related_name='dimension_trends')
    stage_name = models.CharField(max_length=100)
    dimension_name = models.CharField(max_length=255, blank=True, default='')
    level = models.CharField(max_length=10, choices=LEVEL_CHOICES)
    # Scores
    normalized_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    previous_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    delta = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    direction = models.CharField(max_length=10, choices=DIRECTION_CHOICES, default='new')
    # Signal composition
    signal_count = models.PositiveIntegerField(default=0)
    positive_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    negative_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    cautious_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    omission_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    # Metadata
    confidence_low = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    confidence_high = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('100.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [['brand', 'sampling_run', 'level', 'stage_name', 'dimension_name']]
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['brand', 'stage_name', 'dimension_name', 'created_at']),
            models.Index(fields=['brand', 'level', 'created_at']),
        ]

    def __str__(self):
        label = self.dimension_name or self.stage_name or 'Overall'
        arrow = {'up': '↑', 'down': '↓', 'stable': '→', 'new': '●'}.get(self.direction, '?')
        return f"{label} ({self.level}) = {self.normalized_score} {arrow}"


class CategoryBenchmark(models.Model):
    """
    Aggregated scores across all brands in a category.
    Updated after each run via update_or_create.
    """
    LEVEL_CHOICES = [
        ('dimension', 'Dimension'),
        ('stage', 'Stage'),
        ('overall', 'Overall'),
    ]

    industry = models.CharField(max_length=50)
    specific_category = models.CharField(max_length=255, blank=True, default='')
    stage_name = models.CharField(max_length=100)
    dimension_name = models.CharField(max_length=255, blank=True, default='')
    level = models.CharField(max_length=10, choices=LEVEL_CHOICES)
    # Aggregated stats
    avg_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    median_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    p25_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    p75_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    min_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    max_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('100.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    sample_size = models.PositiveIntegerField(default=0)
    run_count = models.PositiveIntegerField(default=0)
    # Competitor landscape
    top_competitors = models.JSONField(default=list, blank=True)
    avg_competitor_count = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'))
    # What works
    high_performer_patterns = models.JSONField(default=list, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [['industry', 'specific_category', 'level', 'stage_name', 'dimension_name']]
        indexes = [
            models.Index(fields=['industry', 'level']),
            models.Index(fields=['industry', 'specific_category', 'level']),
        ]

    def __str__(self):
        label = self.dimension_name or self.stage_name or 'Overall'
        return f"{self.industry} benchmark: {label} ({self.level}) avg={self.avg_score}"


class RunSummary(models.Model):
    """
    Denormalized summary per (brand, sampling_run) for fast dashboard queries.
    One query gets everything the dashboard needs.
    """
    DIRECTION_CHOICES = [
        ('up', 'Improving'),
        ('down', 'Declining'),
        ('stable', 'Stable'),
        ('new', 'New'),
    ]

    brand = models.ForeignKey('brand.Brand', on_delete=models.CASCADE, related_name='run_summaries')
    sampling_run = models.ForeignKey('sampling.SamplingRun', on_delete=models.CASCADE, related_name='run_summary')
    # Overall scores
    overall_score = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    previous_overall_score = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    overall_delta = models.DecimalField(max_digits=6, decimal_places=2, null=True, blank=True)
    overall_direction = models.CharField(max_length=10, choices=DIRECTION_CHOICES, default='new')
    # Signal composition
    total_signals = models.PositiveIntegerField(default=0)
    positive_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    negative_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    cautious_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    omission_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    risk_flagged_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
    )
    # Competitor summary
    competitor_count = models.PositiveIntegerField(default=0)
    top_competitor = models.CharField(max_length=255, blank=True, default='')
    top_competitor_sov = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    brand_sov = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True)
    # Vulnerability summary
    vulnerability_count = models.PositiveIntegerField(default=0)
    critical_vulnerabilities = models.PositiveIntegerField(default=0)
    # Stage scores (denormalized for fast access)
    stage_scores = models.JSONField(default=dict, blank=True)
    # Strongest/weakest
    strongest_dimension = models.CharField(max_length=255, blank=True, default='')
    weakest_dimension = models.CharField(max_length=255, blank=True, default='')
    biggest_gain = models.JSONField(default=dict, blank=True)
    biggest_drop = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [['brand', 'sampling_run']]
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['brand', 'created_at']),
        ]

    def __str__(self):
        arrow = {'up': '↑', 'down': '↓', 'stable': '→', 'new': '●'}.get(self.overall_direction, '?')
        return f"{self.brand.name} run summary: {self.overall_score} {arrow}"
