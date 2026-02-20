import os
from django.http import FileResponse
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response

from app.brand.models import Brand
from .models import GeneratedReport
from .serializers import GeneratedReportSerializer, GenerateReportRequestSerializer
from .services import ReportGenerationService


def _resolve_brand(brand_id_or_slug):
    """Resolve brand by numeric ID or brand_id slug."""
    try:
        return Brand.objects.get(pk=int(brand_id_or_slug))
    except (ValueError, TypeError):
        return Brand.objects.get(brand_id=brand_id_or_slug)


@api_view(['POST'])
@permission_classes([IsAuthenticated])
def generate_report(request):
    ser = GenerateReportRequestSerializer(data=request.data)
    ser.is_valid(raise_exception=True)
    data = ser.validated_data

    try:
        brand = _resolve_brand(data['brand_id'])
    except Brand.DoesNotExist:
        return Response({'error': 'Brand not found'}, status=status.HTTP_404_NOT_FOUND)

    svc = ReportGenerationService()
    report_type = data['report_type']
    fmt = data['format']

    if report_type == 'comprehensive':
        report = svc.generate_comprehensive_pdf(brand, data.get('parameters', {}))
    elif fmt == 'csv':
        report = svc.generate_csv_report(brand, report_type, data.get('parameters', {}))
    elif fmt == 'json':
        report = svc.generate_json_report(brand, report_type, data.get('parameters', {}))
    elif fmt == 'pdf':
        report = svc.generate_pdf_report(brand, report_type, data.get('parameters', {}))
    else:
        return Response({'error': 'Unsupported format'}, status=status.HTTP_400_BAD_REQUEST)

    return Response(GeneratedReportSerializer(report).data, status=status.HTTP_201_CREATED)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def list_reports(request):
    brand_param = request.query_params.get('brand')
    qs = GeneratedReport.objects.all()
    if brand_param:
        try:
            brand = _resolve_brand(brand_param)
            qs = qs.filter(brand=brand)
        except Brand.DoesNotExist:
            return Response([], status=status.HTTP_200_OK)
    return Response(GeneratedReportSerializer(qs, many=True).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
def report_detail(request, pk):
    try:
        report = GeneratedReport.objects.get(pk=pk)
    except GeneratedReport.DoesNotExist:
        return Response({'error': 'Not found'}, status=status.HTTP_404_NOT_FOUND)
    return Response(GeneratedReportSerializer(report).data)


@api_view(['GET'])
@permission_classes([IsAuthenticated])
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
