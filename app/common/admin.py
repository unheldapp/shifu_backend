from django.contrib import admin
from .models import AuditLog


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ['app_name', 'model_name', 'object_id', 'change_type', 'changed_by', 'created_at']
    list_filter = ['app_name', 'model_name', 'change_type', 'created_at']
    search_fields = ['change_description', 'app_name', 'model_name']
    readonly_fields = ['content_type', 'object_id', 'content_object', 'app_name', 'model_name', 'created_at']
    date_hierarchy = 'created_at'
    
    fieldsets = (
        ('Object Information', {
            'fields': ('content_type', 'object_id', 'content_object', 'app_name', 'model_name')
        }),
        ('Change Information', {
            'fields': ('change_type', 'change_description', 'changed_by')
        }),
        ('Data Snapshots', {
            'fields': ('old_data', 'new_data', 'metadata'),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at',)
        }),
    )
    
    def has_add_permission(self, request):
        # Prevent manual creation - use AuditLog.log_change() instead
        return False
    
    def has_change_permission(self, request, obj=None):
        # Audit logs are immutable
        return False
    
    def has_delete_permission(self, request, obj=None):
        # Allow deletion for cleanup if needed
        return super().has_delete_permission(request, obj)


