import os
from django.http import FileResponse
from rest_framework import status
from rest_framework.decorators import api_view
from rest_framework.response import Response

from app.brand.models import Brand
from .models import GeneratedReport
from .serializers import GeneratedReportSerializer, GenerateReportRequestSerializer
from .services import ReportGenerationService


@api_view(['POST'])
def generate_report(request):
    ser = GenerateReportRequestSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    data = ser.validated_data

    try:
        brand = Brand.objects.get(id=data['brand_id'])
    except Brand.DoesNotExist:
        return Response({'error': 'Brand not found'}, status=status.HTTP_404_NOT_FOUND)

    svc = ReportGenerationService()
    fmt = data['format']
    if fmt == 'csv':
        report = svc.generate_csv_report(brand, data['report_type'], data.get('parameters', {}))
    elif fmt == 'json':
        report = svc.generate_json_report(brand, data['report_type'], data.get('parameters', {}))
    elif fmt == 'pdf':
        report = svc.generate_pdf_report(brand, data['report_type'], data.get('parameters', {}))
    else:
        return Response({'error': 'Unsupported format'}, status=status.HTTP_400_BAD_REQUEST)

    return Response(GeneratedReportSerializer(report).data, status=status.HTTP_201_CREATED)


@api_view(['GET'])
def list_reports(request):
    brand_id = request.query_params.get('brand')
    qs = GeneratedReport.objects.all()
    if brand_id:
        qs = qs.filter(brand_id=brand_id)
    return Response(GeneratedReportSerializer(qs, many=True).data)


@api_view(['GET'])
def report_detail(request, pk):
    try:
        report = GeneratedReport.objects.get(pk=pk)
    except GeneratedReport.DoesNotExist:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(GeneratedReportSerializer(report).data)


@api_view(['GET'])
def download_report(request, pk):
    try:
        report = GeneratedReport.objects.get(pk=pk)
    except GeneratedReport.DoesNotExist:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)

    if not report.file_path or not os.path.exists(report.file_path):
        return Response({'error': 'File not available'}, status=status.HTTP_404_NOT_FOUND)

    filename = os.path.basename(report.file_path)
    content_types = {
        'csv': 'text/csv',
        'json': 'application/json',
        'pdf': 'application/pdf',
    }
    response = FileResponse(
        open(report.file_path, 'rb'),
        content_type=content_types.get(report.format, 'application/octet-stream'),
    )
    response['Content-Disposition'] = f'attachment; filename="{filename}"'
    return response
