from rest_framework import serializers
from .models import GeneratedReport


class GeneratedReportSerializer(serializers.ModelSerializer):
    class Meta:
        model = GeneratedReport
        fields = '__all__'
        read_only_fields = ['status', 'file_path', 'file_size', 'error_message', 'generated_at', 'created_at']


class GenerateReportRequestSerializer(serializers.Serializer):
    brand_id = serializers.CharField()  # Accepts numeric PK or brand_id slug
    report_type = serializers.ChoiceField(choices=GeneratedReport.REPORT_TYPE_CHOICES)
    format = serializers.ChoiceField(choices=GeneratedReport.FORMAT_CHOICES)
    parameters = serializers.DictField(required=False, default=dict)
