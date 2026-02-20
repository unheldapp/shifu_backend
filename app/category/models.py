from django.db import models
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone
from decimal import Decimal
import uuid


class CategoryProfile(models.Model):
    """
    Defines a product category to be analyzed by the Category Intelligence Engine.
    Maps entire categories (e.g., "skincare", "maternal healthcare") before
    any brand onboards.
    """

    INDUSTRY_CHOICES = [
        ('flights', 'Flights'),
        ('hotels', 'Hotels'),
        ('ecommerce', 'E-commerce'),
        ('fintech', 'Fintech'),
        ('saas', 'SaaS'),
        ('healthcare', 'Healthcare'),
        ('education', 'Education'),
        ('retail', 'Retail'),
        ('food_delivery', 'Food Delivery'),
        ('automotive', 'Automotive'),
        ('real_estate', 'Real Estate'),
        ('insurance', 'Insurance'),
        ('travel', 'Travel'),
        ('other', 'Other'),
    ]

    ENRICHMENT_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    # -- Basic Information ---------------------------------------------------
    name = models.CharField(
        max_length=255,
        unique=True,
        help_text="Category name (e.g., 'Face Moisturizers')"
    )
    slug = models.SlugField(
        max_length=255,
        unique=True,
        db_index=True,
        help_text="URL-friendly identifier (auto-generated from name if not provided)"
    )
    industry = models.CharField(
        max_length=50,
        choices=INDUSTRY_CHOICES,
        default='other',
        help_text="Primary industry/vertical"
    )
    description = models.TextField(
        blank=True,
        help_text="Category description"
    )

    # -- Hierarchical Structure ----------------------------------------------
    parent = models.ForeignKey(
        'self',
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name='subcategories',
        help_text="Parent category in the hierarchy"
    )
    level = models.CharField(
        max_length=20,
        choices=[
            ('industry', 'Industry'),
            ('category', 'Category'),
            ('subcategory', 'Subcategory')
        ],
        default='category',
        help_text="Level in the hierarchy"
    )
    display_name = models.CharField(
        max_length=200,
        blank=True,
        help_text="Short name for prompts, e.g. 'face wash' instead of 'Face Wash India'"
    )

    # -- Category Intelligence -----------------------------------------------
    sub_categories = models.JSONField(
        default=list,
        blank=True,
        help_text="Sub-categories (e.g., ['Anti-aging', 'Hydrating', 'SPF'])"
    )
    key_entities = models.JSONField(
        default=dict,
        blank=True,
        help_text="Key entities map (e.g., {'ingredients': ['niacinamide'], 'concerns': ['acne'], 'features': ['SPF 50']})"
    )
    buyer_personas = models.JSONField(
        default=list,
        blank=True,
        help_text="Buyer personas (e.g., [{'name': 'Budget student', 'age_range': '18-24', 'priorities': ['price', 'effectiveness']}])"
    )
    target_regions = models.JSONField(
        default=list,
        blank=True,
        help_text="Target regions (e.g., ['India', 'US'])"
    )
    known_brands = models.JSONField(
        default=list,
        blank=True,
        help_text="Pre-seeded known brands in this category"
    )

    # -- AI Enrichment -------------------------------------------------------
    ai_enrichment = models.JSONField(
        default=dict,
        blank=True,
        help_text="AI-generated category intelligence"
    )
    enrichment_status = models.CharField(
        max_length=20,
        choices=ENRICHMENT_STATUS_CHOICES,
        default='pending',
        help_text="Status of AI enrichment pipeline"
    )

    # -- Organization (multi-tenancy) ----------------------------------------
    organization = models.ForeignKey(
        'accounts.Organization',
        on_delete=models.CASCADE,
        related_name='categories',
        null=True,
        blank=True,
        help_text="Organization that owns this category"
    )

    # -- Relationships -------------------------------------------------------
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='categories_created'
    )

    # -- Status & Timestamps -------------------------------------------------
    is_active = models.BooleanField(
        default=True,
        help_text="Whether this category is active"
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        indexes = [
            models.Index(fields=['industry']),
            models.Index(fields=['slug']),
            models.Index(fields=['is_active']),
        ]
        verbose_name = 'Category Profile'
        verbose_name_plural = 'Category Profiles'

    def __str__(self):
        return self.name

    def save(self, *args, **kwargs):
        # Auto-generate slug from name if not provided
        if not self.slug:
            from django.utils.text import slugify
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

    @property
    def brand_registry_slug(self):
        """Returns the slug to use for brand registry lookup.
        Subcategories use their parent category's slug."""
        if self.level == 'subcategory' and self.parent:
            return self.parent.slug
        return self.slug

    @property
    def prompt_display_name(self):
        """Name used in prompt templates. Uses display_name if set, otherwise derives from name."""
        return self.display_name or self.name

    @property
    def scans_count(self):
        """Count of scans for this category."""
        return self.scans.count()

    @property
    def latest_scan(self):
        """Get the most recent completed scan."""
        return self.scans.filter(status='completed').first()


class CategoryScan(models.Model):
    """
    A single scan execution for a category.
    Analogous to SamplingRun but operates at the category level
    without any brand context.
    """

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('extracting', 'Extracting Mentions'),
        ('computing_metrics', 'Computing Metrics'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    SCAN_TYPE_CHOICES = [
        ('full', 'Full Scan'),
        ('sentinel', 'Sentinel Scan'),
        ('refresh', 'Refresh Scan'),
    ]

    # Primary key
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Relationships
    category = models.ForeignKey(
        CategoryProfile,
        on_delete=models.CASCADE,
        related_name='scans',
        help_text="Category being scanned"
    )

    # Status & type
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True,
        help_text="Current status of the scan"
    )
    scan_type = models.CharField(
        max_length=20,
        choices=SCAN_TYPE_CHOICES,
        default='full',
        help_text="Type of scan: full, sentinel, or refresh"
    )

    # Prompt statistics
    total_prompts = models.PositiveIntegerField(default=0, help_text="Total prompts to execute")
    completed_prompts = models.PositiveIntegerField(default=0, help_text="Successfully completed prompts")
    failed_prompts = models.PositiveIntegerField(default=0, help_text="Failed prompts")

    # Cost tracking
    total_tokens = models.PositiveIntegerField(default=0, help_text="Total tokens used")
    estimated_cost = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        default=0,
        help_text="Estimated cost in USD"
    )

    # Results summary
    brands_discovered = models.PositiveIntegerField(default=0, help_text="Number of unique brands discovered")
    total_mentions = models.PositiveIntegerField(default=0, help_text="Total brand mentions extracted")

    # Model configuration
    model_used = models.CharField(
        max_length=100,
        default='gpt-4o-mini',
        help_text="AI model used for this scan"
    )

    # Timing
    started_at = models.DateTimeField(null=True, blank=True, help_text="When the scan started")
    completed_at = models.DateTimeField(null=True, blank=True, help_text="When the scan completed")

    # Metadata
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Additional scan metadata (configuration, filters, etc.)"
    )
    error_message = models.TextField(blank=True, help_text="Error message if scan failed")

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['category', 'status']),
            models.Index(fields=['status', 'created_at']),
        ]
        verbose_name = 'Category Scan'
        verbose_name_plural = 'Category Scans'

    def __str__(self):
        return f"Scan {self.id} - {self.category.name} ({self.scan_type}) - {self.status}"

    @property
    def success_rate(self):
        """Calculate success rate as percentage."""
        if self.total_prompts == 0:
            return 0
        return (self.completed_prompts / self.total_prompts) * 100

    @property
    def is_complete(self):
        """Check if scan is in a terminal state."""
        return self.status in ['completed', 'failed']

    def mark_started(self):
        """Mark the scan as started."""
        self.status = 'running'
        self.started_at = timezone.now()
        self.save(update_fields=['status', 'started_at', 'updated_at'])

    def mark_completed(self):
        """Mark the scan as completed."""
        self.status = 'completed'
        self.completed_at = timezone.now()
        self.save(update_fields=['status', 'completed_at', 'updated_at'])

    def mark_failed(self, error_msg=''):
        """Mark the scan as failed."""
        self.status = 'failed'
        self.completed_at = timezone.now()
        self.error_message = error_msg
        self.save(update_fields=['status', 'completed_at', 'error_message', 'updated_at'])

    def mark_status(self, status):
        """Update the scan to an arbitrary valid status."""
        self.status = status
        self.save(update_fields=['status', 'updated_at'])


class CategoryPrompt(models.Model):
    """
    Category-level prompt not tied to any brand.
    Used to probe AI models about an entire product category
    to discover brand mentions, positioning, and competitive landscape.
    """

    STAGE_CHOICES = [
        ('awareness', 'Awareness'),
        ('consideration', 'Consideration'),
        ('comparison', 'Comparison'),
        ('trust_risk', 'Trust & Risk'),
        ('conversion', 'Conversion'),
    ]

    INTENT_TYPE_CHOICES = [
        ('compare', 'Compare'),
        ('explain', 'Explain'),
        ('evaluate', 'Evaluate'),
        ('warn', 'Warn'),
        ('decide', 'Decide'),
    ]

    PROMPT_ROLE_CHOICES = [
        ('canonical', 'Canonical'),
        ('exploratory', 'Exploratory'),
        ('stress', 'Stress'),
    ]

    SOURCE_CHOICES = [
        ('ai_generated', 'AI Generated'),
        ('manual', 'Manual'),
        ('web_flavor', 'Web Flavor'),
    ]

    TIER_CHOICES = [
        (1, 'Core'),      # Run every scan (~50-80 per subcategory)
        (2, 'Deep'),      # Run monthly/on-demand (~150-200)
        (3, 'Exhaustive'), # Run quarterly/premium (~500+)
    ]

    # Relationships
    category = models.ForeignKey(
        CategoryProfile,
        on_delete=models.CASCADE,
        related_name='prompts',
        help_text="Category this prompt belongs to"
    )

    # Prompt content
    text = models.TextField(help_text="The prompt text")

    # Classification
    stage = models.CharField(
        max_length=30,
        choices=STAGE_CHOICES,
        db_index=True,
        help_text="Decision stage this prompt targets"
    )
    dimension = models.CharField(
        max_length=255,
        help_text="The decision dimension this prompt targets"
    )
    intent_type = models.CharField(
        max_length=10,
        choices=INTENT_TYPE_CHOICES,
        default='explain',
        db_index=True,
        help_text="Intent type of the prompt"
    )
    persona = models.CharField(
        max_length=255,
        blank=True,
        help_text="Which buyer persona this prompt targets"
    )
    prompt_role = models.CharField(
        max_length=15,
        choices=PROMPT_ROLE_CHOICES,
        default='canonical',
        db_index=True,
        help_text="Role of the prompt: canonical for scoring, exploratory for insights, stress for edge cases"
    )
    source = models.CharField(
        max_length=20,
        choices=SOURCE_CHOICES,
        default='ai_generated',
        help_text="How this prompt was created"
    )

    # Quality
    confidence_score = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        default=Decimal('0.50'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('1.00'))],
        help_text="Confidence in this prompt's quality (0.0-1.0)"
    )

    # Tier for cost control
    tier = models.PositiveSmallIntegerField(
        choices=TIER_CHOICES,
        default=2,
        db_index=True,
        help_text="Tier for cost control: 1=Core (run every scan), 2=Deep (monthly), 3=Exhaustive (quarterly)"
    )

    # Status & metadata
    is_active = models.BooleanField(
        default=True,
        help_text="Whether this prompt is active"
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Additional prompt metadata"
    )

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-confidence_score', 'text']
        indexes = [
            models.Index(fields=['category', 'stage']),
            models.Index(fields=['category', 'prompt_role']),
        ]
        verbose_name = 'Category Prompt'
        verbose_name_plural = 'Category Prompts'

    def __str__(self):
        return f"[{self.stage}/{self.prompt_role}] {self.text[:80]}..."


class CategoryScanExecution(models.Model):
    """
    Individual prompt execution within a category scan.
    Stores the raw AI response and execution metadata for each prompt.
    """

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    # Primary key
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Relationships
    scan = models.ForeignKey(
        CategoryScan,
        on_delete=models.CASCADE,
        related_name='executions',
        help_text="The category scan this execution belongs to"
    )
    prompt = models.ForeignKey(
        CategoryPrompt,
        on_delete=models.CASCADE,
        related_name='scan_executions',
        help_text="The prompt being executed"
    )

    # Execution details
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True
    )
    model = models.CharField(
        max_length=100,
        help_text="Actual model used (e.g., 'gpt-4o-mini')"
    )
    temperature = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        default=Decimal('0.40'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('2.00'))],
        help_text="Temperature setting for generation"
    )

    # Response data (immutable)
    response_text = models.TextField(blank=True, help_text="Raw AI response text")
    tokens_used = models.PositiveIntegerField(default=0, help_text="Total tokens consumed")
    prompt_tokens = models.PositiveIntegerField(default=0, help_text="Prompt tokens")
    completion_tokens = models.PositiveIntegerField(default=0, help_text="Completion tokens")

    # Cost tracking
    estimated_cost = models.DecimalField(
        max_digits=10,
        decimal_places=6,
        default=0,
        help_text="Estimated cost for this execution in USD"
    )

    # Metadata (citations, provider-specific data)
    metadata = models.JSONField(default=dict, blank=True, help_text="Additional execution metadata")

    # Processing flags
    extraction_completed = models.BooleanField(
        default=False,
        help_text="Whether brand mention extraction has been completed"
    )
    embedding_stored = models.BooleanField(
        default=False,
        help_text="Whether the response embedding has been stored"
    )

    # Error handling
    error_message = models.TextField(blank=True, help_text="Error message if execution failed")

    # Timing
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        unique_together = [['scan', 'prompt']]
        indexes = [
            models.Index(fields=['scan', 'status']),
        ]
        verbose_name = 'Category Scan Execution'
        verbose_name_plural = 'Category Scan Executions'

    def __str__(self):
        return f"Execution {self.id} - {self.prompt.text[:50]}... - {self.status}"

    @property
    def is_successful(self):
        """Check if execution was successful."""
        return self.status == 'completed' and not self.error_message


class CategoryBrandMention(models.Model):
    """
    Individual brand mention extracted from a category scan response.
    Captures positional, semantic, and contextual data about each
    brand reference found in an AI response.
    """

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
    ]

    # Relationships
    execution = models.ForeignKey(
        CategoryScanExecution,
        on_delete=models.CASCADE,
        related_name='brand_mentions',
        help_text="The execution this mention was extracted from"
    )
    scan = models.ForeignKey(
        CategoryScan,
        on_delete=models.CASCADE,
        related_name='brand_mentions',
        help_text="Denormalized: the scan for fast queries"
    )

    # Brand identification
    brand_name = models.CharField(
        max_length=255,
        db_index=True,
        help_text="Normalized brand name"
    )
    raw_name = models.CharField(
        max_length=255,
        help_text="Exact text matched in the response"
    )

    # Position data
    mention_position = models.PositiveIntegerField(
        default=0,
        help_text="Order in response (1 = first mentioned)"
    )
    character_offset = models.PositiveIntegerField(
        default=0,
        help_text="Character offset in the response text"
    )
    paragraph_number = models.PositiveIntegerField(
        default=1,
        help_text="Paragraph number where the mention appears"
    )
    context_sentence = models.TextField(
        blank=True,
        help_text="The sentence containing the brand mention"
    )

    # Sentiment & role
    sentiment = models.CharField(
        max_length=20,
        choices=SENTIMENT_CHOICES,
        default='neutral',
        help_text="Sentiment of the mention"
    )
    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES,
        default='listed',
        help_text="Role the brand plays in this mention"
    )

    # Extracted attributes
    adjectives = models.JSONField(
        default=list,
        blank=True,
        help_text="Adjectives associated with the brand (e.g., ['affordable', 'clinical', 'premium'])"
    )
    features = models.JSONField(
        default=list,
        blank=True,
        help_text="Product features mentioned (e.g., ['niacinamide', 'SPF 50'])"
    )
    problems_addressed = models.JSONField(
        default=list,
        blank=True,
        help_text="Problems the brand addresses (e.g., ['acne', 'dark spots'])"
    )
    trust_signals = models.JSONField(
        default=list,
        blank=True,
        help_text="Trust signals associated with the brand (e.g., ['dermatologist-recommended'])"
    )

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['mention_position']
        indexes = [
            models.Index(fields=['scan', 'brand_name']),
            models.Index(fields=['brand_name', 'created_at']),
        ]
        verbose_name = 'Category Brand Mention'
        verbose_name_plural = 'Category Brand Mentions'

    def __str__(self):
        return f"{self.brand_name} ({self.role}) in execution {self.execution_id}"


class CategoryBrandIndex(models.Model):
    """
    Aggregated metrics per brand per category scan -- the core V1 output.
    Provides mention rates, share of voice, sentiment, positional data,
    role breakdowns, and trend deltas for each discovered brand.
    """

    # Relationships
    scan = models.ForeignKey(
        CategoryScan,
        on_delete=models.CASCADE,
        related_name='brand_index',
        help_text="The scan these metrics belong to"
    )
    category = models.ForeignKey(
        CategoryProfile,
        on_delete=models.CASCADE,
        related_name='brand_indices',
        help_text="Denormalized: the category for fast queries"
    )

    # Brand identification
    brand_name = models.CharField(
        max_length=255,
        db_index=True,
        help_text="Brand name (normalized)"
    )

    # -- V1 Core Metrics -----------------------------------------------------
    mention_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
        help_text="Percentage of prompts where brand appears (0-100)"
    )
    first_mention_share = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
        help_text="Percentage of prompts where brand is mentioned first (0-100)"
    )
    share_of_voice = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100.00'))],
        help_text="Brand mentions / total mentions * 100 (0-100)"
    )
    avg_sentiment_score = models.DecimalField(
        max_digits=4,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text="Average sentiment score (-1.00 to +1.00)"
    )

    # -- Position Metrics ----------------------------------------------------
    avg_position = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        default=Decimal('0.00'),
        help_text="Average mention position (lower = better)"
    )
    total_mentions = models.PositiveIntegerField(
        default=0,
        help_text="Total number of brand mentions across all executions"
    )
    total_prompts_appeared = models.PositiveIntegerField(
        default=0,
        help_text="Number of prompts where the brand appeared"
    )

    # -- Role Breakdown ------------------------------------------------------
    recommended_count = models.PositiveIntegerField(
        default=0,
        help_text="Times brand was recommended"
    )
    compared_count = models.PositiveIntegerField(
        default=0,
        help_text="Times brand was compared"
    )
    warned_count = models.PositiveIntegerField(
        default=0,
        help_text="Times brand was warned against"
    )
    listed_count = models.PositiveIntegerField(
        default=0,
        help_text="Times brand was simply listed"
    )

    # -- Stage Breakdown -----------------------------------------------------
    stage_metrics = models.JSONField(
        default=dict,
        blank=True,
        help_text="Per-stage metrics: {stage: {mention_rate, first_mention_share, sov, sentiment}}"
    )

    # -- Top Attributes ------------------------------------------------------
    top_adjectives = models.JSONField(
        default=list,
        blank=True,
        help_text="Top adjectives (e.g., [{'adjective': 'affordable', 'count': 15}])"
    )
    top_features = models.JSONField(
        default=list,
        blank=True,
        help_text="Top features mentioned with this brand"
    )
    top_problems = models.JSONField(
        default=list,
        blank=True,
        help_text="Top problems this brand addresses"
    )
    top_trust_signals = models.JSONField(
        default=list,
        blank=True,
        help_text="Top trust signals associated with this brand"
    )

    # -- Co-occurrence -------------------------------------------------------
    co_occurring_brands = models.JSONField(
        default=list,
        blank=True,
        help_text="Brands that frequently co-occur (e.g., [{'brand': 'X', 'co_occurrence_rate': 0.72}])"
    )

    # -- Deltas (from previous scan) -----------------------------------------
    mention_rate_delta = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Change in mention rate from previous scan"
    )
    first_mention_share_delta = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Change in first mention share from previous scan"
    )
    sov_delta = models.DecimalField(
        max_digits=6,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Change in share of voice from previous scan"
    )

    # -- Multi-Turn Funnel Metrics -------------------------------------------
    funnel_survival_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="% of conversations where brand survives from Turn 1 to final turn (0-100)"
    )
    funnel_appearance_rate = models.JSONField(
        default=dict,
        blank=True,
        help_text="Per-turn appearance rate: {'1': 85.0, '2': 60.0, '3': 30.0, '4': 15.0}"
    )
    avg_final_position = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="Average position in the final turn (lower = better)"
    )
    recommendation_hold_rate = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text="% of conversations where AI holds its recommendation when challenged (0-100)"
    )
    elimination_triggers = models.JSONField(
        default=list,
        blank=True,
        help_text="Constraints that caused this brand to drop: [{'trigger': 'budget', 'frequency': 5}]"
    )
    total_conversations = models.PositiveIntegerField(
        default=0,
        help_text="Number of conversation threads where this brand appeared"
    )
    survived_conversations = models.PositiveIntegerField(
        default=0,
        help_text="Number of conversation threads where this brand survived to the final turn"
    )

    # -- Embedding -----------------------------------------------------------
    embedding_id = models.CharField(
        max_length=255,
        blank=True,
        help_text="Pinecone vector ID for brand centroid embedding"
    )

    # -- Rank ----------------------------------------------------------------
    rank = models.PositiveIntegerField(
        default=0,
        help_text="Brand rank in this scan (by mention_rate, 1 = highest)"
    )

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [['scan', 'brand_name']]
        ordering = ['-mention_rate']
        indexes = [
            models.Index(fields=['category', 'brand_name']),
            models.Index(fields=['scan', 'rank']),
        ]
        verbose_name = 'Category Brand Index'
        verbose_name_plural = 'Category Brand Indices'

    def __str__(self):
        return f"{self.brand_name} — MR:{self.mention_rate}% FMS:{self.first_mention_share}% SoV:{self.share_of_voice}% (#{self.rank})"

    @property
    def is_trending_up(self):
        """Check if brand is trending up based on mention rate delta."""
        return self.mention_rate_delta is not None and self.mention_rate_delta > 0

    @property
    def is_trending_down(self):
        """Check if brand is trending down based on mention rate delta."""
        return self.mention_rate_delta is not None and self.mention_rate_delta < 0

    @property
    def dominant_role(self):
        """Return the most common role for this brand."""
        roles = {
            'recommended': self.recommended_count,
            'compared': self.compared_count,
            'warned_against': self.warned_count,
            'listed': self.listed_count,
        }
        return max(roles, key=roles.get) if any(roles.values()) else 'listed'


# =============================================================================
# Multi-Turn Conversation Models
# =============================================================================

class ConversationThread(models.Model):
    """
    A multi-turn conversation simulating a real consumer's AI interaction.

    Each thread starts with a seed prompt (Turn 1) from CategoryPrompt and
    progresses through narrowing, comparison, and decision turns.  The same
    seed prompt can spawn multiple threads (one per buyer persona).

    Turn structure:
        Turn 1 — Opening:    broad category question (from CategoryPrompt)
        Turn 2 — Narrowing:  add persona-specific constraint
        Turn 3 — Comparison: compare top brands from Turn 2
        Turn 4 — Decision:   seek final recommendation / push back

    Key outputs:
        - brands_by_turn: snapshot of brands mentioned at each turn
        - funnel_data:    computed survival / elimination analysis
    """

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    # Primary key
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Relationships
    scan = models.ForeignKey(
        CategoryScan,
        on_delete=models.CASCADE,
        related_name='conversation_threads',
        help_text="The category scan this conversation belongs to"
    )
    category = models.ForeignKey(
        CategoryProfile,
        on_delete=models.CASCADE,
        related_name='conversation_threads',
        help_text="Category being explored"
    )
    seed_prompt = models.ForeignKey(
        CategoryPrompt,
        on_delete=models.CASCADE,
        related_name='conversation_threads',
        help_text="The opening prompt that starts this conversation"
    )

    # Persona context
    persona_config = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Buyer persona used for narrowing. "
            "e.g. {'name': 'Budget student', 'age_range': '18-24', "
            "'priorities': ['price', 'effectiveness']}"
        )
    )

    # Execution config
    model = models.CharField(
        max_length=100,
        default='gpt-4o-mini',
        help_text="AI model used for this conversation"
    )
    total_turns = models.PositiveIntegerField(
        default=4,
        help_text="Total turns in the conversation"
    )

    # Status
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True,
    )

    # Brand tracking per turn — the core multi-turn signal
    brands_by_turn = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Brands mentioned at each turn. "
            "{'1': ['CeraVe', 'Neutrogena', ...], '2': ['CeraVe', ...], ...}"
        )
    )

    # Funnel analysis — computed after all turns complete
    funnel_data = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Computed funnel analysis: survival_rates, elimination_triggers, "
            "position_shifts, recommendation_held, final_pick"
        )
    )

    # Cost tracking
    total_tokens = models.PositiveIntegerField(default=0)
    estimated_cost = models.DecimalField(
        max_digits=10, decimal_places=6, default=0
    )

    # Error handling
    error_message = models.TextField(blank=True)

    # Timing
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    # Metadata
    metadata = models.JSONField(default=dict, blank=True)

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['scan', 'status']),
            models.Index(fields=['category', 'status']),
        ]
        verbose_name = 'Conversation Thread'
        verbose_name_plural = 'Conversation Threads'

    def __str__(self):
        persona = self.persona_config.get('name', 'default')
        return (
            f"Thread {str(self.id)[:8]} — "
            f"{self.category.name} / {persona} — {self.status}"
        )

    def mark_started(self):
        self.status = 'running'
        self.started_at = timezone.now()
        self.save(update_fields=['status', 'started_at', 'updated_at'])

    def mark_completed(self):
        self.status = 'completed'
        self.completed_at = timezone.now()
        self.save(update_fields=['status', 'completed_at', 'updated_at'])

    def mark_failed(self, error_msg=''):
        self.status = 'failed'
        self.completed_at = timezone.now()
        self.error_message = error_msg
        self.save(update_fields=[
            'status', 'completed_at', 'error_message', 'updated_at',
        ])

    @property
    def survivor_brands(self):
        """Brands that appear in both the first and last turn."""
        turns = self.brands_by_turn or {}
        first = set(turns.get('1', []))
        last_key = str(self.total_turns)
        last = set(turns.get(last_key, []))
        return sorted(first & last)

    @property
    def eliminated_brands(self):
        """Brands that appeared in Turn 1 but not in the final turn."""
        turns = self.brands_by_turn or {}
        first = set(turns.get('1', []))
        last_key = str(self.total_turns)
        last = set(turns.get(last_key, []))
        return sorted(first - last)

    @property
    def funnel_survival_rate(self):
        """% of Turn 1 brands that survive to the final turn."""
        turns = self.brands_by_turn or {}
        first = set(turns.get('1', []))
        if not first:
            return 0.0
        last_key = str(self.total_turns)
        last = set(turns.get(last_key, []))
        return round(len(first & last) / len(first) * 100, 1)


class ConversationTurn(models.Model):
    """
    A single turn (message) within a multi-turn conversation thread.

    Stores both user messages (the prompts we send) and assistant messages
    (the AI's responses).  For assistant turns, brand extraction data is
    stored for funnel analysis.
    """

    ROLE_CHOICES = [
        ('user', 'User'),
        ('assistant', 'Assistant'),
        ('system', 'System'),
    ]

    TURN_STRATEGY_CHOICES = [
        ('opening', 'Opening — broad category question'),
        ('narrow', 'Narrow — add persona constraint'),
        ('compare', 'Compare — head-to-head brand comparison'),
        ('decide', 'Decide — final recommendation / pushback'),
    ]

    # Primary key
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Relationships
    thread = models.ForeignKey(
        ConversationThread,
        on_delete=models.CASCADE,
        related_name='turns',
        help_text="The conversation this turn belongs to"
    )

    # Turn identity
    turn_number = models.PositiveIntegerField(
        help_text="Sequential turn number (1-based). Odd = user, Even = assistant pair."
    )
    role = models.CharField(
        max_length=10,
        choices=ROLE_CHOICES,
        help_text="Message role: user or assistant"
    )
    strategy = models.CharField(
        max_length=15,
        choices=TURN_STRATEGY_CHOICES,
        blank=True,
        help_text="The strategy used to generate this turn (user turns only)"
    )

    # Content
    content = models.TextField(
        help_text="The message content (prompt text or AI response)"
    )

    # Brand extraction (populated for assistant turns)
    brands_mentioned = models.JSONField(
        default=list,
        blank=True,
        help_text="Brands found in this turn's response (assistant turns only)"
    )
    brand_positions = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Brand position data: {'CeraVe': {'position': 1, 'role': 'recommended'}, ...}"
        )
    )

    # Token / cost tracking
    tokens_used = models.PositiveIntegerField(default=0)
    prompt_tokens = models.PositiveIntegerField(default=0)
    completion_tokens = models.PositiveIntegerField(default=0)
    estimated_cost = models.DecimalField(
        max_digits=10, decimal_places=6, default=0
    )

    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['thread', 'turn_number']
        unique_together = [['thread', 'turn_number', 'role']]
        indexes = [
            models.Index(fields=['thread', 'turn_number']),
        ]
        verbose_name = 'Conversation Turn'
        verbose_name_plural = 'Conversation Turns'

    def __str__(self):
        preview = self.content[:60] + '...' if len(self.content) > 60 else self.content
        return f"T{self.turn_number} [{self.role}] {preview}"


class DiscoveredBrand(models.Model):
    """
    Unknown brand candidates discovered during extraction for manual audit.
    
    This table stores brand-like candidates found in AI responses that are NOT
    in the category's brand registry. They require manual review before being
    added to CategoryBrandMention. This keeps the main table clean with only
    registry-matched brands.
    """

    STATUS_CHOICES = [
        ('pending', 'Pending Review'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    # Relationships
    category = models.ForeignKey(
        CategoryProfile,
        on_delete=models.CASCADE,
        related_name='discovered_brands',
        help_text="Category this discovered brand belongs to"
    )

    # Brand identification
    brand_name = models.CharField(
        max_length=200,
        help_text="Canonical/normalized brand name"
    )

    # Occurrence metrics  
    mention_count = models.PositiveIntegerField(
        default=1,
        help_text="Total mentions across all responses in this category"
    )
    prompt_count = models.PositiveIntegerField(
        default=1,
        help_text="Number of unique prompts this brand appeared in"
    )

    # Context for auditor
    sample_contexts = models.JSONField(
        default=list,
        help_text="Up to 3 sample sentences for manual review"
    )

    # Review status
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True,
        help_text="Review status for manual audit workflow"
    )

    # Timestamps
    first_seen = models.DateTimeField(
        auto_now_add=True,
        help_text="When this brand candidate was first discovered"
    )
    last_seen = models.DateTimeField(
        auto_now=True,
        help_text="When this brand candidate was last updated"
    )
    reviewed_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When this brand was reviewed (approved/rejected)"
    )

    class Meta:
        unique_together = [['category', 'brand_name']]
        ordering = ['-mention_count', '-last_seen']
        indexes = [
            models.Index(fields=['category', 'status']),
            models.Index(fields=['status', 'mention_count']),
        ]
        verbose_name = 'Discovered Brand'
        verbose_name_plural = 'Discovered Brands'

    def __str__(self):
        return f"{self.brand_name} ({self.category.name}) - {self.mention_count} mentions - {self.status}"

    def approve(self):
        """Mark this discovered brand as approved."""
        from django.utils import timezone
        self.status = 'approved'
        self.reviewed_at = timezone.now()
        self.save(update_fields=['status', 'reviewed_at'])

    def reject(self):
        """Mark this discovered brand as rejected."""
        from django.utils import timezone
        self.status = 'rejected'
        self.reviewed_at = timezone.now()
        self.save(update_fields=['status', 'reviewed_at'])


class CitationSource(models.Model):
    """
    A unique citation domain/source that AI models reference.
    Domain-level deduplication — one record per domain.
    """

    SOURCE_TYPE_CHOICES = [
        ('media', 'Media / Lifestyle Publication'),
        ('blog', 'Blog / Review Site'),
        ('ecommerce', 'E-commerce / Marketplace'),
        ('news', 'News'),
        ('video', 'Video'),
        ('social', 'Social Media'),
        ('deals', 'Deals / Coupons'),
        ('trade', 'Trade / B2B'),
        ('brand', 'Brand Official'),
        ('medical', 'Medical / Health Authority'),
        ('reference', 'Reference / Encyclopedia'),
        ('aggregator', 'Aggregator / Comparison'),
        ('other', 'Other / Unclassified'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    domain = models.CharField(max_length=255, unique=True, db_index=True)
    source_type = models.CharField(max_length=20, choices=SOURCE_TYPE_CHOICES, default='other', db_index=True)
    source_subtype = models.CharField(max_length=50, blank=True, default='')
    display_name = models.CharField(max_length=255, blank=True, help_text="Human-friendly name (e.g., 'iDiva')")
    notes = models.TextField(blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['domain']
        indexes = [
            models.Index(fields=['source_type']),
        ]

    def __str__(self):
        return f"{self.domain} ({self.source_type})"


class CitationInstance(models.Model):
    """
    A specific citation URL found in a scan execution's response.
    Links a URL to its source domain, the execution that cited it,
    and the scan/category for aggregation.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # Relationships
    source = models.ForeignKey(
        CitationSource,
        on_delete=models.CASCADE,
        related_name='instances',
    )
    execution = models.ForeignKey(
        'CategoryScanExecution',
        on_delete=models.CASCADE,
        related_name='citation_instances',
    )
    scan = models.ForeignKey(
        'CategoryScan',
        on_delete=models.CASCADE,
        related_name='citation_instances',
    )
    category = models.ForeignKey(
        'CategoryProfile',
        on_delete=models.CASCADE,
        related_name='citation_instances',
    )

    # The actual URL
    url = models.URLField(max_length=2000)

    # Optional: page-level metadata (populated by optional scraper)
    page_title = models.CharField(max_length=500, blank=True)
    content_type = models.CharField(
        max_length=30, blank=True,
        help_text="Detected content type: review, listicle, product_page, article, etc."
    )

    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        unique_together = [['execution', 'url']]
        indexes = [
            models.Index(fields=['source', '-created_at']),
            models.Index(fields=['scan']),
            models.Index(fields=['category']),
        ]

    def __str__(self):
        return f"{self.url[:80]} → {self.source.domain}"
