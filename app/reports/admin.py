from django.contrib import admin
from .models import GeneratedReport


@admin.register(GeneratedReport)
class GeneratedReportAdmin(admin.ModelAdmin):
    list_display = ['title', 'brand', 'report_type', 'format', 'status', 'created_at']
    list_filter = ['report_type', 'format', 'status']
    search_fields = ['title', 'brand__name']
    readonly_fields = ['created_at', 'generated_at']
