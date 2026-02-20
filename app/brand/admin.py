from django.contrib import admin
from .models import Brand


@admin.register(Brand)
class BrandAdmin(admin.ModelAdmin):
    list_display = ['name', 'brand_id', 'industry', 'onboarding_status', 'decision_spaces_count', 'created_at']
    list_filter = ['industry', 'onboarding_status', 'company_size', 'created_at']
    search_fields = ['name', 'brand_id', 'slug', 'description']
    readonly_fields = ['created_at', 'updated_at', 'decision_spaces_count', 'active_decision_space']
    fieldsets = (
        ('Basic Information', {
            'fields': ('name', 'slug', 'brand_id', 'description')
        }),
        ('Business Information', {
            'fields': ('industry', 'company_size', 'region', 'website', 'logo_url')
        }),
        ('Onboarding', {
            'fields': ('onboarding_status',)
        }),
        ('Relations', {
            'fields': ('created_by',)
        }),
        ('Metadata', {
            'fields': ('metadata',)
        }),
        ('Statistics', {
            'fields': ('decision_spaces_count', 'active_decision_space')
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at')
        }),
    )
    
    def decision_spaces_count(self, obj):
        return obj.decision_spaces.count()
    decision_spaces_count.short_description = 'Decision Spaces'
    
    def active_decision_space(self, obj):
        active = obj.active_decision_space
        return active if active else 'None'
    active_decision_space.short_description = 'Active Decision Space'


