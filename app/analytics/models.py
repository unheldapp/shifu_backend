from django.db import models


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
