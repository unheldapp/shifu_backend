from django.db import models
from django.contrib.auth.models import User
from django.core.validators import RegexValidator


class Brand(models.Model):
    """
    Brand model for managing brand information and onboarding.

    Enhanced with rich profile data that feeds into AI prompt generation,
    competitor discovery, and influence scoring pipelines.
    """
    # ── Organization (multi-tenancy) ──────────────────────────────────
    organization = models.ForeignKey(
        'accounts.Organization',
        on_delete=models.CASCADE,
        related_name='brands',
        null=True,
        blank=True,
        help_text="Organization that owns this brand",
    )

    ONBOARDING_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('in_progress', 'In Progress'),
        ('enriching', 'AI Enrichment Running'),
        ('active', 'Active'),
        ('archived', 'Archived'),
    ]
    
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
    
    COMPANY_SIZE_CHOICES = [
        ('startup', 'Startup (1-50)'),
        ('small', 'Small (51-200)'),
        ('medium', 'Medium (201-1000)'),
        ('large', 'Large (1001-5000)'),
        ('enterprise', 'Enterprise (5000+)'),
    ]

    PRICING_TIER_CHOICES = [
        ('budget', 'Budget'),
        ('mid', 'Mid-Range'),
        ('premium', 'Premium'),
        ('enterprise', 'Enterprise'),
        ('freemium', 'Freemium'),
    ]
    
    # ── Basic Information ────────────────────────────────────────────────
    name = models.CharField(max_length=255, unique=True, help_text="Brand name")
    slug = models.SlugField(
        max_length=255,
        unique=True,
        db_index=True,
        help_text="URL-friendly identifier (auto-generated from name if not provided)"
    )
    brand_id = models.CharField(
        max_length=255,
        unique=True,
        db_index=True,
        validators=[RegexValidator(regex=r'^[a-z0-9-]+$', message='Only lowercase letters, numbers, and hyphens allowed')],
        help_text="Unique brand identifier (e.g., 'paytm-flights')"
    )
    brand_aliases = models.JSONField(
        default=list,
        blank=True,
        help_text="Alternative names/spellings the brand is known by (e.g., ['Janitri', 'Janitri Innovations'])"
    )
    
    # ── Business Information ─────────────────────────────────────────────
    industry = models.CharField(
        max_length=50,
        choices=INDUSTRY_CHOICES,
        default='other',
        help_text="Primary industry/vertical"
    )
    company_size = models.CharField(
        max_length=20,
        choices=COMPANY_SIZE_CHOICES,
        blank=True,
        null=True,
        help_text="Company size"
    )
    founded_year = models.PositiveIntegerField(
        null=True,
        blank=True,
        help_text="Year the company was founded"
    )
    pricing_tier = models.CharField(
        max_length=20,
        choices=PRICING_TIER_CHOICES,
        blank=True,
        help_text="Primary pricing tier (budget/mid/premium/enterprise/freemium)"
    )
    website = models.URLField(blank=True, help_text="Brand website URL")
    logo_url = models.URLField(blank=True, help_text="Logo image URL")
    
    # ── Location / Geography ─────────────────────────────────────────────
    country = models.CharField(
        max_length=100,
        blank=True,
        help_text="Headquarters country (e.g., 'India', 'United States')"
    )
    city = models.CharField(
        max_length=100,
        blank=True,
        help_text="Headquarters city (e.g., 'Bangalore', 'San Francisco')"
    )
    operating_regions = models.JSONField(
        default=list,
        blank=True,
        help_text="Regions where the brand operates (e.g., ['India', 'Southeast Asia', 'Africa'])"
    )
    region = models.CharField(
        max_length=100,
        blank=True,
        help_text="DEPRECATED — use country + operating_regions. Kept for backward compat."
    )
    
    # ── Products & Audience ──────────────────────────────────────────────
    key_products = models.JSONField(
        default=list,
        blank=True,
        help_text="List of key products/services (e.g., ['KEYAR', 'DAKSH', 'Fetal Monitor Pro'])"
    )
    value_proposition = models.TextField(
        blank=True,
        help_text="Core value proposition — what makes this brand unique (AI-enrichable)"
    )
    primary_audience = models.TextField(
        blank=True,
        help_text="Primary target audience description (e.g., 'First-time mothers in tier-2 Indian cities, age 22-35')"
    )
    known_competitors = models.JSONField(
        default=list,
        blank=True,
        help_text="Competitors the brand knows about (user-provided, e.g., ['Philips Avalon', 'Owlet'])"
    )
    
    # ── Target Markets & Category ────────────────────────────────────────
    target_markets = models.JSONField(
        default=list,
        blank=True,
        help_text="Target markets (e.g., ['B2B', 'B2C']). Can have multiple markets."
    )
    specific_category = models.CharField(
        max_length=255,
        blank=True,
        help_text="Specific category/sub-vertical (e.g., 'maternal healthcare', 'pregnancy monitoring'). More specific than industry."
    )
    
    # ── Onboarding & Status ──────────────────────────────────────────────
    onboarding_status = models.CharField(
        max_length=20,
        choices=ONBOARDING_STATUS_CHOICES,
        default='pending',
        db_index=True,
        help_text="Onboarding status"
    )
    
    # ── AI Enrichment ────────────────────────────────────────────────────
    ai_enrichment = models.JSONField(
        default=dict,
        blank=True,
        help_text="AI-generated brand intelligence: brand_summary, market_position, key_differentiators, buyer_concerns, review_themes"
    )
    enrichment_status = models.CharField(
        max_length=20,
        choices=[
            ('pending', 'Pending'),
            ('running', 'Running'),
            ('completed', 'Completed'),
            ('failed', 'Failed'),
        ],
        default='pending',
        help_text="Status of AI enrichment pipeline"
    )
    enriched_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When AI enrichment was last completed"
    )
    
    # ── Metadata & Description ───────────────────────────────────────────
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Additional brand metadata (custom fields, integrations, etc.)"
    )
    description = models.TextField(blank=True, help_text="Brand description")
    
    # ── Relationships ────────────────────────────────────────────────────
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='brands_created'
    )
    
    # ── Timestamps ───────────────────────────────────────────────────────
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        ordering = ['name']
        indexes = [
            models.Index(fields=['brand_id']),
            models.Index(fields=['slug']),
            models.Index(fields=['onboarding_status']),
            models.Index(fields=['industry']),
            models.Index(fields=['country']),
        ]
    
    def __str__(self):
        return self.name
    
    def save(self, *args, **kwargs):
        # Auto-generate slug from name if not provided
        if not self.slug:
            from django.utils.text import slugify
            self.slug = slugify(self.name)
        
        # Auto-generate brand_id from slug if not provided
        if not self.brand_id:
            self.brand_id = self.slug
        
        super().save(*args, **kwargs)
    
    @property
    def decision_spaces_count(self):
        """Count of decision spaces for this brand."""
        return self.decision_spaces.count()
    
    @property
    def active_decision_space(self):
        """Get the active decision space for this brand."""
        return self.decision_spaces.filter(is_active=True).first()
    
    @property
    def location_display(self):
        """Human-readable location string."""
        parts = []
        if self.city:
            parts.append(self.city)
        if self.country:
            parts.append(self.country)
        return ', '.join(parts) if parts else self.region or 'Unknown'
    
    @property
    def all_names(self):
        """All names/aliases for this brand (for prompt filtering)."""
        names = [self.name]
        if self.brand_aliases:
            names.extend(self.brand_aliases)
        return names
    
    @property
    def competitor_names_display(self):
        """Combined known + AI-discovered competitors for display."""
        names = set()
        if self.known_competitors:
            names.update(self.known_competitors)
        # Add from ALL decision spaces' CompetitorContext records
        from app.decisionspace.models import CompetitorContext
        db_comps = CompetitorContext.objects.filter(
            decision_space__brand=self
        ).values_list('name', flat=True)
        names.update(db_comps)
        return sorted(names)

