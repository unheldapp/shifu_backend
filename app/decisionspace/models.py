from django.db import models
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator
from django.contrib.contenttypes.fields import GenericRelation
from decimal import Decimal
import json


class TimeStampedModel(models.Model):
    """Abstract base model with created and modified timestamps."""
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class DecisionSpace(TimeStampedModel):
    """
    Main decision space container for a brand.
    Supports versioning - each change creates a new version.
    """
    VERTICAL_CHOICES = [
        ('flights', 'Flights'),
        ('hotels', 'Hotels'),
        ('ecommerce', 'E-commerce'),
        ('fintech', 'Fintech'),
        ('saas', 'SaaS'),
        ('healthcare', 'Healthcare'),
        ('education', 'Education'),
        ('other', 'Other'),
    ]
    
    # Link to Brand model (replaces brand_id and brand_name)
    # Temporarily nullable for migration, will be made required after data migration
    brand = models.ForeignKey(
        'brand.Brand',
        on_delete=models.CASCADE,
        related_name='decision_spaces',
        null=True,
        blank=True,
        help_text="Brand this decision space belongs to"
    )
    # Keep old fields temporarily for migration
    brand_id_old = models.CharField(max_length=255, db_index=True, null=True, blank=True, help_text="DEPRECATED: Use brand.brand_id")
    brand_name_old = models.CharField(max_length=255, null=True, blank=True, help_text="DEPRECATED: Use brand.name")
    vertical = models.CharField(
        max_length=50,
        choices=VERTICAL_CHOICES,
        default='other',
        help_text="High-level business vertical (can be derived from brand.industry). Use specific_category for detailed category."
    )
    target_market = models.CharField(
        max_length=10,
        choices=[('B2B', 'B2B'), ('B2C', 'B2C')],
        default='B2C',
        help_text="Target market for this decision space (B2B or B2C). Required — each market gets its own space."
    )
    specific_category = models.CharField(
        max_length=255,
        blank=True,
        help_text="Specific category/sub-vertical (e.g., 'maternal healthcare', 'pregnancy monitoring'). Inherits from brand if not set."
    )
    version = models.PositiveIntegerField(default=1, help_text="Version number for this decision space")
    is_active = models.BooleanField(default=True, help_text="Whether this version is currently active")
    created_by = models.ForeignKey(
        User, 
        on_delete=models.SET_NULL, 
        null=True, 
        blank=True,
        related_name='decision_spaces'
    )
    target_countries = models.JSONField(
        default=list, blank=True,
        help_text="Countries to generate region-specific prompts for (e.g., ['India', 'US', 'UK'])"
    )
    metadata = models.JSONField(default=dict, blank=True, help_text="Additional metadata")
    parent_version = models.ForeignKey(
        'self',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='child_versions',
        help_text="Reference to the previous version"
    )
    
    class Meta:
        unique_together = [['brand', 'target_market', 'version']]
        indexes = [
            models.Index(fields=['brand', 'target_market', 'version']),
            models.Index(fields=['brand', 'is_active']),
            models.Index(fields=['brand_id_old', 'version']),  # Temporary for migration
        ]
        ordering = ['-version']
    
    def __str__(self):
        return f"{self.brand.name} (v{self.version})"
    
    @property
    def brand_id(self):
        """Backward compatibility: return brand.brand_id or brand_id_old"""
        return self.brand.brand_id if self.brand else (self.brand_id_old or '')
    
    @property
    def brand_name(self):
        """Backward compatibility: return brand.name or brand_name_old"""
        return self.brand.name if self.brand else (self.brand_name_old or '')
    
    def create_new_version(self, user=None):
        """Create a new version based on this one."""
        new_version = DecisionSpace.objects.create(
            brand=self.brand,
            vertical=self.vertical,
            target_market=self.target_market,
            version=self.version + 1,
            is_active=False,
            created_by=user,
            parent_version=self,
            metadata=self.metadata.copy()
        )
        # Copy all related objects
        for stage in self.stages.all():
            new_stage = DecisionStage.objects.create(
                decision_space=new_version,
                name=stage.name,
                order=stage.order,
                description=stage.description
            )
            for dimension in stage.dimensions.all():
                new_dimension = DecisionDimension.objects.create(
                    stage=new_stage,
                    name=dimension.name,
                    weight=dimension.weight,
                    description=dimension.description
                )
                for prompt in dimension.prompts.all():
                    DecisionPrompt.objects.create(
                        dimension=new_dimension,
                        text=prompt.text,
                        prompt_type=prompt.prompt_type,
                        prompt_set_role=prompt.prompt_set_role,
                        intent_type=prompt.intent_type,
                        confidence_score=prompt.confidence_score,
                        confidence_inputs=prompt.confidence_inputs.copy() if prompt.confidence_inputs else {},
                        source=prompt.source,
                        is_validated=prompt.is_validated,
                        usage_count=0,  # Reset usage count for new version
                        metadata=prompt.metadata.copy() if prompt.metadata else {}
                    )
        return new_version


class DecisionStage(TimeStampedModel):
    """
    Decision stages represent phases in the buyer's journey.
    Default stages: Awareness, Consideration, Comparison, Trust/Risk, Conversion
    """
    DEFAULT_STAGES = [
        ('awareness', 'Awareness'),
        ('consideration', 'Consideration'),
        ('comparison', 'Comparison'),
        ('trust_risk', 'Trust / Risk'),
        ('conversion', 'Conversion / Choice'),
    ]
    
    decision_space = models.ForeignKey(
        DecisionSpace,
        on_delete=models.CASCADE,
        related_name='stages'
    )
    name = models.CharField(max_length=100, help_text="Stage name (e.g., 'Trust', 'Comparison')")
    order = models.PositiveIntegerField(default=0, help_text="Display order")
    description = models.TextField(blank=True, help_text="Description of what this stage represents")
    
    class Meta:
        unique_together = [['decision_space', 'name']]
        ordering = ['order', 'name']
    
    def __str__(self):
        return f"{self.decision_space.brand.name} - {self.name}"


class DecisionDimension(TimeStampedModel):
    """
    Decision dimensions within a stage.
    Each dimension has a weight that represents business importance.
    """
    stage = models.ForeignKey(
        DecisionStage,
        on_delete=models.CASCADE,
        related_name='dimensions'
    )
    name = models.CharField(max_length=255, help_text="Dimension name (e.g., 'Refund reliability')")
    weight = models.DecimalField(
        max_digits=5,
        decimal_places=4,
        validators=[MinValueValidator(0), MaxValueValidator(1)],
        help_text="Business importance weight (0.0 to 1.0)"
    )
    description = models.TextField(blank=True, help_text="Description of this dimension")
    
    class Meta:
        unique_together = [['stage', 'name']]
        ordering = ['-weight', 'name']
    
    def __str__(self):
        return f"{self.stage.name} - {self.name}"


class DecisionPrompt(TimeStampedModel):
    """
    Decision prompts that represent buyer intent.
    Stratified into canonical (stable measurement), exploratory (insight mining),
    and stress (edge-case) roles for measurement stability.
    """
    PROMPT_SOURCE_CHOICES = [
        ('ai_generated', 'AI Generated'),
        ('manual', 'Manual'),
        ('validated', 'Validated'),
        ('web_discovered', 'Web Discovered'),
    ]
    
    PROMPT_TYPE_CHOICES = [
        ('generic', 'Generic - No brand mention'),
        ('brand_aware', 'Brand Aware - Mentions category/vertical'),
        ('brand_specific', 'Brand Specific - Mentions brand name'),
    ]

    PROMPT_SET_ROLE_CHOICES = [
        ('canonical', 'Canonical - Stable weekly measurement'),
        ('exploratory', 'Exploratory - Insight mining'),
        ('stress', 'Stress - Edge case / panic scenarios'),
    ]

    INTENT_TYPE_CHOICES = [
        ('compare', 'Compare options'),
        ('explain', 'Explain / educate'),
        ('evaluate', 'Evaluate specific product'),
        ('warn', 'Warn about risks'),
        ('decide', 'Help make final decision'),
    ]
    
    dimension = models.ForeignKey(
        DecisionDimension,
        on_delete=models.CASCADE,
        related_name='prompts'
    )
    text = models.TextField(help_text="The prompt text")
    prompt_type = models.CharField(
        max_length=20,
        choices=PROMPT_TYPE_CHOICES,
        default='generic',
        db_index=True,
        help_text="Type of prompt based on buyer journey stage"
    )
    prompt_set_role = models.CharField(
        max_length=15,
        choices=PROMPT_SET_ROLE_CHOICES,
        default='exploratory',
        db_index=True,
        help_text="Role in the measurement system: canonical for scoring, exploratory for insights, stress for edge cases"
    )
    intent_type = models.CharField(
        max_length=10,
        choices=INTENT_TYPE_CHOICES,
        default='explain',
        db_index=True,
        help_text="Primary intent of the prompt (compare, explain, evaluate, warn, decide)"
    )
    confidence_score = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('1.00'))],
        default=Decimal('0.50'),
        help_text="Computed confidence score (0.0 to 1.0) derived from confidence_inputs"
    )
    confidence_inputs = models.JSONField(
        default=dict,
        blank=True,
        help_text="Structured confidence inputs: word_count_score, intent_clarity, emotion_level, format_quality"
    )
    source = models.CharField(
        max_length=20,
        choices=PROMPT_SOURCE_CHOICES,
        default='manual',
        help_text="How this prompt was created"
    )
    is_validated = models.BooleanField(
        default=False,
        help_text="Whether this prompt has been validated by a human"
    )
    usage_count = models.PositiveIntegerField(
        default=0,
        help_text="Number of times this prompt has been used in analysis"
    )
    last_validated_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When this prompt was last validated"
    )
    validated_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='validated_prompts',
        help_text="User who validated this prompt"
    )
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Additional prompt metadata (AI model used, generation params, etc.)"
    )
    
    class Meta:
        ordering = ['-confidence_score', 'text']
        indexes = [
            models.Index(fields=['confidence_score']),
            models.Index(fields=['source']),
            models.Index(fields=['is_validated']),
            models.Index(fields=['prompt_set_role']),
            models.Index(fields=['intent_type']),
            models.Index(fields=['prompt_set_role', 'prompt_type']),
        ]
    
    def save(self, *args, **kwargs):
        """Save method with optional migration logic."""
        # Migration logic removed - confidence_level_old field was removed
        super().save(*args, **kwargs)
    
    def __str__(self):
        return f"{self.dimension.name}: {self.text[:50]}..."
    
    @property
    def confidence_level(self):
        """
        Convert numeric confidence_score to categorical level for display.
        Returns: 'low', 'medium', or 'high'
        """
        score = float(self.confidence_score)
        if score >= 0.67:
            return 'high'
        elif score >= 0.34:
            return 'medium'
        else:
            return 'low'
    
    @confidence_level.setter
    def confidence_level(self, value):
        """Set confidence_score from categorical level."""
        mapping = {
            'high': Decimal('0.75'),
            'medium': Decimal('0.50'),
            'low': Decimal('0.25'),
        }
        self.confidence_score = mapping.get(value.lower(), Decimal('0.50'))


class CompetitorContext(TimeStampedModel):
    """
    Optional competitor context for a decision space.
    Enables omission detection later.
    """
    COMPETITOR_TYPES = [
        ('primary', 'Primary Competitor'),
        ('substitute', 'Substitute Option'),
        ('generic', 'Generic Category'),
    ]
    
    decision_space = models.ForeignKey(
        DecisionSpace,
        on_delete=models.CASCADE,
        related_name='competitors'
    )
    name = models.CharField(max_length=255, help_text="Competitor or category name")
    competitor_type = models.CharField(
        max_length=20,
        choices=COMPETITOR_TYPES,
        default='primary'
    )
    metadata = models.JSONField(default=dict, blank=True)
    
    class Meta:
        unique_together = [['decision_space', 'name']]
    
    def __str__(self):
        return f"{self.decision_space.brand.name} - {self.name} ({self.competitor_type})"


# DecisionSpaceVersionHistory has been moved to app.common.models.AuditLog
# Use AuditLog.log_change() to track changes instead

