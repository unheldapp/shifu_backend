from django.db import models
from django.utils import timezone


class ResponseIntelligence(models.Model):
    """Layer 1+2 intelligence extracted from a single AI response."""

    sampling_execution = models.OneToOneField(
        'sampling.SamplingPromptExecution',
        on_delete=models.CASCADE,
        related_name='intelligence',
    )
    brand_mentions = models.JSONField(default=list, blank=True)
    share_of_voice = models.JSONField(default=dict, blank=True)
    recommendation_order = models.JSONField(default=list, blank=True)
    omissions = models.JSONField(default=list, blank=True)
    feature_attributions = models.JSONField(default=list, blank=True)
    mention_count = models.IntegerField(default=0)
    processed_at = models.DateTimeField(default=timezone.now)
    layer_versions = models.JSONField(
        default=dict, blank=True,
        help_text='Tracks which layer versions processed this, e.g. {"layer1": "1.0", "layer2": "1.0"}',
    )
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ['-processed_at']

    def __str__(self):
        return f"Intelligence for execution {self.sampling_execution_id}"


class BrandMention(models.Model):
    """Individual brand mention within a response."""

    SENTIMENT_CHOICES = [
        ('positive', 'Positive'),
        ('negative', 'Negative'),
        ('neutral', 'Neutral'),
        ('mixed', 'Mixed'),
    ]

    ROLE_CHOICES = [
        ('recommended', 'Recommended'),
        ('compared', 'Compared'),
        ('warned_against', 'Warned Against'),
        ('listed', 'Listed'),
        ('not_mentioned', 'Not Mentioned'),
    ]

    response_intelligence = models.ForeignKey(
        ResponseIntelligence,
        on_delete=models.CASCADE,
        related_name='mentions',
    )
    brand_name = models.CharField(max_length=255)
    brand = models.ForeignKey(
        'brand.Brand',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='intelligence_mentions',
    )
    mention_count = models.IntegerField(default=0)
    first_position = models.IntegerField(default=0, help_text='Character offset of first mention')
    first_paragraph = models.IntegerField(default=1, help_text='Paragraph number (1-indexed)')
    contexts = models.JSONField(default=list, blank=True, help_text='Sentence snippets containing mention')
    sentiment = models.CharField(max_length=20, choices=SENTIMENT_CHOICES, default='neutral')
    sentiment_scores = models.JSONField(
        default=dict, blank=True,
        help_text='{"positive": float, "negative": float, "neutral": float}',
    )
    role = models.CharField(max_length=20, choices=ROLE_CHOICES, default='listed')
    features_attributed = models.JSONField(default=list, blank=True)
    is_target_brand = models.BooleanField(default=False)
    is_known_competitor = models.BooleanField(default=False)

    class Meta:
        ordering = ['first_position']

    def __str__(self):
        return f"{self.brand_name} in {self.response_intelligence_id}"


class KnowledgeGraphEdge(models.Model):
    """Graph edge connecting entities observed in AI responses."""

    source_type = models.CharField(max_length=50)
    source_name = models.CharField(max_length=255)
    relationship = models.CharField(max_length=50)
    target_type = models.CharField(max_length=50)
    target_name = models.CharField(max_length=255)
    weight = models.FloatField(default=1.0)
    first_seen = models.DateTimeField(default=timezone.now)
    last_seen = models.DateTimeField(default=timezone.now)
    observation_count = models.IntegerField(default=1)
    sampling_run = models.ForeignKey(
        'sampling.SamplingRun',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='knowledge_edges',
    )
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=['source_type', 'source_name', 'relationship', 'target_type', 'target_name'],
                name='idx_kg_edge_lookup',
            ),
        ]

    def __str__(self):
        return f"({self.source_type}:{self.source_name}) -[{self.relationship}]-> ({self.target_type}:{self.target_name})"


class CitationExtract(models.Model):
    """Citation/URL extracted from an AI response."""

    CITATION_TYPE_CHOICES = [
        ('direct_link', 'Direct Link'),
        ('reference', 'Reference'),
        ('source_mention', 'Source Mention'),
        ('study_citation', 'Study/Paper Citation'),
    ]

    response_intelligence = models.ForeignKey(
        ResponseIntelligence,
        on_delete=models.CASCADE,
        related_name='citations',
    )
    url = models.URLField(max_length=2000, blank=True, default='')
    domain = models.CharField(max_length=255, blank=True, default='')
    anchor_text = models.CharField(max_length=500, blank=True, default='')
    context_sentence = models.TextField(blank=True, default='')
    cited_brand = models.CharField(max_length=255, blank=True, default='')
    citation_type = models.CharField(max_length=20, choices=CITATION_TYPE_CHOICES, default='reference')
    position_in_response = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        indexes = [
            models.Index(fields=['domain', 'response_intelligence'], name='idx_citation_domain_ri'),
        ]
        ordering = ['position_in_response']

    def __str__(self):
        return f"Citation: {self.domain or self.anchor_text} in {self.response_intelligence_id}"


class CompetitiveSnapshot(models.Model):
    """Aggregated competitive intelligence for a sampling run."""

    sampling_run = models.OneToOneField(
        'sampling.SamplingRun',
        on_delete=models.CASCADE,
        related_name='competitive_snapshot',
    )
    brand = models.ForeignKey(
        'brand.Brand',
        on_delete=models.CASCADE,
        related_name='competitive_snapshots',
    )
    summary = models.JSONField(default=dict, blank=True)
    narrative_themes = models.JSONField(null=True, blank=True)
    competitive_position = models.JSONField(null=True, blank=True)
    share_of_voice_avg = models.JSONField(default=dict, blank=True)
    top_competitors = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(default=timezone.now)
    layer3_processed = models.BooleanField(default=False)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Snapshot for {self.brand.name} - run {self.sampling_run_id}"
