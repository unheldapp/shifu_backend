from django.db import models
from django.contrib.auth.models import User
from django.core.validators import MinValueValidator, MaxValueValidator
from django.utils import timezone
import uuid


class SamplingRun(models.Model):
    """
    Represents a single sampling job execution.
    Tracks the overall run status, timing, and metadata.
    """
    RUN_TYPE_CHOICES = [
        ('manual', 'Manual'),
        ('scheduled', 'Scheduled'),
        ('calibration', 'Calibration'),
    ]
    
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('partial', 'Partial'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
        ('cancelled', 'Cancelled'),
    ]

    RUN_SCOPE_CHOICES = [
        ('canonical_only', 'Canonical Only - Weekly influence scoring'),
        ('exploratory', 'Exploratory - Insight mining'),
        ('full', 'Full - All prompt roles'),
        ('stress', 'Stress - Edge case / panic scenarios'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    decision_space = models.ForeignKey(
        'decisionspace.DecisionSpace',
        on_delete=models.CASCADE,
        related_name='sampling_runs',
        help_text="Decision space being sampled"
    )
    decision_space_version = models.PositiveIntegerField(
        help_text="Version of decision space at time of sampling"
    )
    run_type = models.CharField(
        max_length=20,
        choices=RUN_TYPE_CHOICES,
        default='manual',
        help_text="Type of sampling run"
    )
    run_scope = models.CharField(
        max_length=20,
        choices=RUN_SCOPE_CHOICES,
        default='full',
        db_index=True,
        help_text="Which prompt roles are included: canonical_only for scoring, exploratory for insights, full for all"
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True,
        help_text="Current status of the run"
    )
    
    # Execution metadata
    started_at = models.DateTimeField(null=True, blank=True, help_text="When the run started")
    completed_at = models.DateTimeField(null=True, blank=True, help_text="When the run completed")
    created_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='sampling_runs_created'
    )
    
    # Statistics
    total_prompts = models.PositiveIntegerField(default=0, help_text="Total prompts to execute")
    completed_prompts = models.PositiveIntegerField(default=0, help_text="Successfully completed prompts")
    failed_prompts = models.PositiveIntegerField(default=0, help_text="Failed prompts")
    tier_a_count = models.PositiveIntegerField(default=0, help_text="Number of Tier A executions")
    tier_b_count = models.PositiveIntegerField(default=0, help_text="Number of Tier B executions")
    
    # Cost tracking
    total_tokens = models.PositiveIntegerField(default=0, help_text="Total tokens used")
    estimated_cost = models.DecimalField(
        max_digits=10,
        decimal_places=4,
        default=0,
        help_text="Estimated cost in USD"
    )
    
    # Metadata
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Additional run metadata (scope filters, model configs, etc.)"
    )
    target_countries = models.JSONField(
        default=list, blank=True,
        help_text="Countries this run covers"
    )
    error_message = models.TextField(blank=True, help_text="Error message if run failed")
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['decision_space', 'status']),
            models.Index(fields=['decision_space', 'decision_space_version']),
            models.Index(fields=['status', 'created_at']),
            models.Index(fields=['run_type', 'created_at']),
        ]
    
    def __str__(self):
        return f"Sampling Run {self.id} - {self.decision_space.brand.name} (v{self.decision_space_version}) - {self.status}"
    
    @property
    def success_rate(self):
        """Calculate success rate as percentage."""
        if self.total_prompts == 0:
            return 0
        return (self.completed_prompts / self.total_prompts) * 100
    
    @property
    def is_complete(self):
        """Check if run is in a terminal state."""
        return self.status in ['completed', 'failed', 'cancelled']
    
    def mark_started(self):
        """Mark the run as started."""
        self.status = 'running'
        self.started_at = timezone.now()
        self.save(update_fields=['status', 'started_at', 'updated_at'])
    
    def mark_completed(self):
        """Mark the run as completed."""
        self.status = 'completed'
        self.completed_at = timezone.now()
        self.save(update_fields=['status', 'completed_at', 'updated_at'])
    
    def mark_failed(self, error_message=''):
        """Mark the run as failed."""
        self.status = 'failed'
        self.completed_at = timezone.now()
        self.error_message = error_message
        self.save(update_fields=['status', 'completed_at', 'error_message', 'updated_at'])
    
    def mark_partial(self):
        """Mark the run as partial (some prompts failed)."""
        self.status = 'partial'
        self.completed_at = timezone.now()
        self.save(update_fields=['status', 'completed_at', 'updated_at'])


class SamplingPromptExecution(models.Model):
    """
    Represents a single prompt execution within a sampling run.
    Stores immutable AI response data.
    """
    TIER_CHOICES = [
        ('A', 'Tier A - Cheap, Stable'),
        ('B', 'Tier B - Expensive, Reasoning'),
    ]
    
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('running', 'Running'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
        ('retrying', 'Retrying'),
    ]
    
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    sampling_run = models.ForeignKey(
        SamplingRun,
        on_delete=models.CASCADE,
        related_name='executions',
        help_text="The sampling run this execution belongs to"
    )
    prompt = models.ForeignKey(
        'decisionspace.DecisionPrompt',
        on_delete=models.CASCADE,
        related_name='sampling_executions',
        help_text="The prompt being executed"
    )
    
    # Execution details
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='pending',
        db_index=True
    )
    tier = models.CharField(
        max_length=1,
        choices=TIER_CHOICES,
        help_text="Model tier assigned for this execution"
    )
    model = models.CharField(
        max_length=100,
        help_text="Actual model used (e.g., 'gpt-4o-mini', 'gpt-4o')"
    )
    temperature = models.DecimalField(
        max_digits=3,
        decimal_places=2,
        default=0.0,
        validators=[MinValueValidator(0), MaxValueValidator(2)],
        help_text="Temperature setting (0 for deterministic)"
    )
    
    # Response data (immutable)
    response_text = models.TextField(blank=True, help_text="Raw AI response text")
    tokens_used = models.PositiveIntegerField(default=0, help_text="Tokens consumed")
    prompt_tokens = models.PositiveIntegerField(default=0, help_text="Prompt tokens")
    completion_tokens = models.PositiveIntegerField(default=0, help_text="Completion tokens")
    
    # Cost tracking
    estimated_cost = models.DecimalField(
        max_digits=10,
        decimal_places=6,
        default=0,
        help_text="Estimated cost for this execution in USD"
    )
    
    # Error handling
    error_message = models.TextField(blank=True, help_text="Error message if execution failed")
    retry_count = models.PositiveIntegerField(default=0, help_text="Number of retry attempts")
    max_retries = models.PositiveIntegerField(default=3, help_text="Maximum retry attempts")
    
    country_context = models.CharField(
        max_length=100, blank=True,
        help_text="Country context for this execution (blank = default/global)"
    )
    
    # Context metadata
    execution_context = models.JSONField(
        default=dict,
        blank=True,
        help_text="Execution context (system prompt, decision stage, dimension, etc.)"
    )
    
    # Timestamps
    started_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['sampling_run', 'status']),
            models.Index(fields=['prompt', 'status']),
            models.Index(fields=['tier', 'status']),
            models.Index(fields=['status', 'created_at']),
        ]
        unique_together = [['sampling_run', 'prompt']]  # One execution per prompt per run
    
    def __str__(self):
        return f"Execution {self.id} - {self.prompt.text[:50]}... - {self.status}"
    
    @property
    def is_successful(self):
        """Check if execution was successful."""
        return self.status == 'completed' and not self.error_message
    
    def mark_started(self):
        """Mark execution as started."""
        self.status = 'running'
        self.started_at = timezone.now()
        self.save(update_fields=['status', 'started_at', 'updated_at'])
    
    def mark_completed(self, response_text, tokens_used, prompt_tokens, completion_tokens, estimated_cost):
        """Mark execution as completed with response data."""
        self.status = 'completed'
        self.response_text = response_text
        self.tokens_used = tokens_used
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.estimated_cost = estimated_cost
        self.completed_at = timezone.now()
        self.save(update_fields=[
            'status', 'response_text', 'tokens_used', 'prompt_tokens',
            'completion_tokens', 'estimated_cost', 'completed_at', 'updated_at'
        ])
    
    def mark_failed(self, error_message):
        """Mark execution as failed."""
        self.status = 'failed'
        self.error_message = error_message
        self.completed_at = timezone.now()
        self.save(update_fields=['status', 'error_message', 'completed_at', 'updated_at'])
    
    def increment_retry(self):
        """Increment retry count and mark as retrying."""
        self.retry_count += 1
        self.status = 'retrying'
        self.save(update_fields=['retry_count', 'status', 'updated_at'])

