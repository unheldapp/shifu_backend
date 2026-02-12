from django.db import models
from django.contrib.auth.models import User
from django.contrib.contenttypes.models import ContentType
from django.contrib.contenttypes.fields import GenericForeignKey


class AuditLog(models.Model):
    """
    Generic audit trail for tracking changes across all apps and models.
    Can be used by any app to log changes to any model.
    """
    CHANGE_TYPES = [
        ('created', 'Created'),
        ('updated', 'Updated'),
        ('deleted', 'Deleted'),
        ('versioned', 'New Version Created'),
        ('field_added', 'Field Added'),
        ('field_removed', 'Field Removed'),
        ('field_updated', 'Field Updated'),
        ('custom', 'Custom Change'),
    ]
    
    # Generic foreign key to track any model instance
    content_type = models.ForeignKey(
        ContentType,
        on_delete=models.CASCADE,
        help_text="The model being audited"
    )
    object_id = models.CharField(
        max_length=255,
        help_text="The ID of the object being audited (supports both integer and UUID)"
    )
    content_object = GenericForeignKey('content_type', 'object_id')
    
    # App and model identification
    app_name = models.CharField(
        max_length=100,
        db_index=True,
        help_text="The app name (e.g., 'decisionspace', 'brand')"
    )
    model_name = models.CharField(
        max_length=100,
        db_index=True,
        help_text="The model name (e.g., 'DecisionSpace', 'Brand')"
    )
    
    # Change information
    change_type = models.CharField(
        max_length=50,
        choices=CHANGE_TYPES,
        db_index=True,
        help_text="Type of change"
    )
    change_description = models.TextField(
        help_text="Human-readable description of what changed"
    )
    
    # Data snapshots
    old_data = models.JSONField(
        null=True,
        blank=True,
        help_text="Previous state (JSON representation of the object before change)"
    )
    new_data = models.JSONField(
        null=True,
        blank=True,
        help_text="New state (JSON representation of the object after change)"
    )
    
    # Metadata
    metadata = models.JSONField(
        default=dict,
        blank=True,
        help_text="Additional metadata about the change (field names, specific values, etc.)"
    )
    
    # User tracking
    changed_by = models.ForeignKey(
        User,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='audit_logs',
        help_text="User who made the change"
    )
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    
    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['app_name', 'model_name']),
            models.Index(fields=['app_name', 'model_name', 'object_id']),
            models.Index(fields=['change_type', 'created_at']),
            models.Index(fields=['content_type', 'object_id']),
        ]
        verbose_name = 'Audit Log'
        verbose_name_plural = 'Audit Logs'
    
    def __str__(self):
        return f"{self.app_name}.{self.model_name} #{self.object_id} - {self.change_type} at {self.created_at}"
    
    @classmethod
    def log_change(
        cls,
        instance,
        change_type: str,
        change_description: str,
        old_data: dict = None,
        new_data: dict = None,
        changed_by: User = None,
        metadata: dict = None
    ):
        """
        Convenience method to log a change for any model instance.
        
        Usage:
            AuditLog.log_change(
                decision_space,
                change_type='updated',
                change_description='Updated vertical to flights',
                old_data={'vertical': 'other'},
                new_data={'vertical': 'flights'},
                changed_by=request.user
            )
        """
        content_type = ContentType.objects.get_for_model(instance)
        app_name = content_type.app_label
        model_name = content_type.model_class().__name__
        
        return cls.objects.create(
            content_type=content_type,
            object_id=instance.pk,
            app_name=app_name,
            model_name=model_name,
            change_type=change_type,
            change_description=change_description,
            old_data=old_data,
            new_data=new_data,
            changed_by=changed_by,
            metadata=metadata or {}
        )

