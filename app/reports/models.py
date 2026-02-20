from django.db import models


class GeneratedReport(models.Model):
    REPORT_TYPE_CHOICES = [
        ('brand_overview', 'Brand Overview'),
        ('competitive_intelligence', 'Competitive Intelligence'),
        ('sampling_run', 'Sampling Run Report'),
        ('influence_scorecard', 'Influence Scorecard'),
        ('vulnerability_report', 'Vulnerability Report'),
        ('comprehensive', 'Comprehensive Report'),
    ]

    FORMAT_CHOICES = [
        ('csv', 'CSV'),
        ('json', 'JSON'),
        ('pdf', 'PDF'),
    ]

    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('generating', 'Generating'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
    ]

    brand = models.ForeignKey(
        'brand.Brand',
        on_delete=models.CASCADE,
        related_name='generated_reports',
    )
    report_type = models.CharField(max_length=30, choices=REPORT_TYPE_CHOICES)
    format = models.CharField(max_length=10, choices=FORMAT_CHOICES)
    title = models.CharField(max_length=255)
    description = models.TextField(blank=True)
    file_path = models.CharField(max_length=500, blank=True)
    file_size = models.IntegerField(null=True, blank=True)
    parameters = models.JSONField(default=dict, blank=True)
    sampling_run = models.ForeignKey(
        'sampling.SamplingRun',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='generated_reports',
    )
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    error_message = models.TextField(blank=True)
    generated_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        indexes = [
            models.Index(fields=['brand', 'report_type']),
            models.Index(fields=['brand', 'created_at']),
        ]

    def __str__(self):
        return f"{self.title} ({self.get_report_type_display()}) - {self.get_status_display()}"
