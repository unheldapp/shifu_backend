"""
Attribution Tracing Models

ContentAudit      — Container for a full content landscape audit
ContentGap        — Specific gap found (brand missing, competitor dominates, etc.)
ContentBrief      — AI-generated brief to close a gap
"""

from django.db import models
from django.core.validators import MinValueValidator, MaxValueValidator
from decimal import Decimal
import uuid


class ContentAudit(models.Model):
    """
    Full content landscape audit for a brand after a sampling run.
    Uses Google Search API to check what content exists for the brand
    vs competitors across each problematic dimension.
    """

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Context
    sampling_run = models.ForeignKey(
        'sampling.SamplingRun',
        on_delete=models.CASCADE,
        related_name='content_audits',
    )
    brand = models.ForeignKey(
        'brand.Brand',
        on_delete=models.CASCADE,
        related_name='content_audits',
    )
    decision_space = models.ForeignKey(
        'decisionspace.DecisionSpace',
        on_delete=models.CASCADE,
        related_name='content_audits',
    )
    action_plan = models.ForeignKey(
        'action.ActionPlan',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='content_audits',
        help_text="The action plan this audit enriches",
    )

    status = models.CharField(
        max_length=15,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True,
    )

    # Results
    brand_web_presence_score = models.IntegerField(
        default=0,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Overall brand web presence score (0-100)",
    )
    content_gap_count = models.IntegerField(default=0)
    competitor_advantage_summary = models.JSONField(
        default=dict,
        blank=True,
        help_text="Summary of competitor content advantages: {name: {score, gap_count}}",
    )
    executive_summary = models.TextField(
        blank=True,
        help_text="AI-generated summary of the content landscape",
    )

    # Cost tracking
    total_searches = models.IntegerField(default=0)
    total_pages_fetched = models.IntegerField(default=0)
    total_ai_calls = models.IntegerField(default=0)
    search_cost_usd = models.DecimalField(
        max_digits=8, decimal_places=4, default=Decimal('0.0000'),
    )
    ai_cost_usd = models.DecimalField(
        max_digits=8, decimal_places=4, default=Decimal('0.0000'),
    )

    # Error tracking
    error_message = models.TextField(blank=True)

    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['brand', '-created_at']),
            models.Index(fields=['sampling_run', 'brand']),
            models.Index(fields=['status']),
        ]

    def __str__(self):
        return f"Content Audit — {self.brand.name} ({self.status}, {self.content_gap_count} gaps)"

    @property
    def total_cost_usd(self):
        return self.search_cost_usd + self.ai_cost_usd


class ContentGap(models.Model):
    """
    A specific content gap identified for a brand.
    Represents a topic/dimension where the brand lacks web content
    or where competitors dominate.
    """

    GAP_TYPE_CHOICES = [
        ('missing_content', 'Missing Content — No brand pages for this topic'),
        ('weak_content', 'Weak Content — Brand pages exist but rank poorly'),
        ('competitor_dominates', 'Competitor Dominates — Competitor content outranks brand'),
        ('no_structured_data', 'No Structured Data — Missing schema/metadata'),
        ('stale_content', 'Stale Content — Brand content is outdated'),
    ]

    SEVERITY_CHOICES = [
        ('critical', 'Critical'),
        ('high', 'High'),
        ('medium', 'Medium'),
        ('low', 'Low'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    content_audit = models.ForeignKey(
        ContentAudit,
        on_delete=models.CASCADE,
        related_name='gaps',
    )
    # Optional link to the action recommendation this gap enriches
    action_recommendation = models.ForeignKey(
        'action.ActionRecommendation',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='content_gaps',
        help_text="The action recommendation this gap provides attribution for",
    )

    # What's the gap
    gap_type = models.CharField(max_length=25, choices=GAP_TYPE_CHOICES, db_index=True)
    topic = models.CharField(max_length=300, help_text="The topic/query this gap relates to")
    dimension_name = models.CharField(max_length=255)
    stage_name = models.CharField(max_length=100)

    # Search evidence
    search_query_brand = models.CharField(
        max_length=500, blank=True,
        help_text="The Google search query used for brand",
    )
    search_query_competitor = models.CharField(
        max_length=500, blank=True,
        help_text="The Google search query used for competitor",
    )
    brand_search_results = models.JSONField(
        default=list, blank=True,
        help_text="Top search results for brand: [{title, url, snippet, position}]",
    )
    competitor_search_results = models.JSONField(
        default=list, blank=True,
        help_text="Top search results for competitor: [{title, url, snippet, position, competitor_name}]",
    )
    brand_result_count = models.IntegerField(
        default=0,
        help_text="Number of relevant brand results found",
    )
    competitor_result_count = models.IntegerField(
        default=0,
        help_text="Number of relevant competitor results found",
    )

    # Severity
    severity = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default='medium', db_index=True)
    impact_score = models.DecimalField(
        max_digits=4, decimal_places=3, default=Decimal('0.500'),
        validators=[MinValueValidator(Decimal('0.000')), MaxValueValidator(Decimal('1.000'))],
    )

    # AI analysis (Layer 3)
    analysis = models.TextField(
        blank=True,
        help_text="AI-generated analysis of why this gap exists and what it means",
    )
    recommendation = models.TextField(
        blank=True,
        help_text="AI-generated specific recommendation to close this gap",
    )

    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-impact_score']
        indexes = [
            models.Index(fields=['content_audit', '-impact_score']),
            models.Index(fields=['gap_type', 'severity']),
        ]

    def __str__(self):
        return f"[{self.severity}] {self.gap_type}: {self.topic[:60]}"


class ContentBrief(models.Model):
    """
    AI-generated content brief to close a specific gap.
    Provides actionable guidance: what to write, target keywords,
    outline, and competitive context.
    """

    CONTENT_TYPE_CHOICES = [
        ('blog_post', 'Blog Post'),
        ('landing_page', 'Landing Page'),
        ('faq_page', 'FAQ / Knowledge Base'),
        ('case_study', 'Case Study'),
        ('comparison_page', 'Comparison Page'),
        ('product_page', 'Product Page'),
        ('press_release', 'Press Release'),
        ('technical_doc', 'Technical Documentation'),
    ]

    PRIORITY_CHOICES = [
        ('critical', 'Critical'),
        ('high', 'High'),
        ('medium', 'Medium'),
        ('low', 'Low'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    content_gap = models.ForeignKey(
        ContentGap,
        on_delete=models.CASCADE,
        related_name='briefs',
    )
    content_audit = models.ForeignKey(
        ContentAudit,
        on_delete=models.CASCADE,
        related_name='briefs',
    )

    # Brief details
    title = models.CharField(max_length=300, help_text="Suggested content title")
    content_type = models.CharField(max_length=20, choices=CONTENT_TYPE_CHOICES)
    target_keywords = models.JSONField(
        default=list,
        help_text="Target keywords: ['keyword1', 'keyword2']",
    )
    outline = models.TextField(
        help_text="Structured content outline",
    )
    key_points = models.JSONField(
        default=list,
        help_text="Key points to cover: ['point1', 'point2']",
    )
    target_audience = models.CharField(
        max_length=300, blank=True,
        help_text="Who this content is for",
    )

    # Competitive context
    competitor_content_to_beat = models.JSONField(
        default=list, blank=True,
        help_text="Competitor pages to outrank: [{url, title, strengths}]",
    )
    differentiators = models.JSONField(
        default=list, blank=True,
        help_text="Key differentiators to emphasize: ['diff1', 'diff2']",
    )

    # Metadata
    estimated_word_count = models.IntegerField(
        default=1000,
        help_text="Suggested word count",
    )
    priority = models.CharField(
        max_length=10, choices=PRIORITY_CHOICES, default='medium', db_index=True,
    )

    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-priority', '-created_at']
        indexes = [
            models.Index(fields=['content_audit', '-priority']),
        ]

    def __str__(self):
        return f"Brief: {self.title[:60]} ({self.content_type})"
