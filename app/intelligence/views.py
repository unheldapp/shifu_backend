from collections import Counter, defaultdict

from rest_framework import viewsets, status
from rest_framework.decorators import api_view, permission_classes, action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.conf import settings

from app.accounts.mixins import OrgScopedQuerysetMixin
from django.db.models import Q, Avg, Count
from django.shortcuts import get_object_or_404

from .models import ResponseIntelligence, BrandMention, KnowledgeGraphEdge, CompetitiveSnapshot, CitationExtract
from .serializers import (
    ResponseIntelligenceSerializer,
    BrandMentionSerializer,
    KnowledgeGraphEdgeSerializer,
    CompetitiveSnapshotSerializer,
    CitationExtractSerializer,
)
from app.brand.models import Brand
from app.sampling.models import SamplingRun


_perms = [IsAuthenticated]


class ResponseIntelligenceViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = ResponseIntelligence.objects.all()
    serializer_class = ResponseIntelligenceSerializer
    permission_classes = _perms
    org_filter_path = 'sampling_execution__sampling_run__decision_space__brand__organization'

    def get_queryset(self):
        qs = super().get_queryset()
        sampling_run = self.request.query_params.get('sampling_run')
        if sampling_run:
            qs = qs.filter(sampling_execution__sampling_run_id=sampling_run)
        return qs.prefetch_related('mentions')


class CompetitiveSnapshotViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = CompetitiveSnapshot.objects.all()
    serializer_class = CompetitiveSnapshotSerializer
    permission_classes = _perms
    org_filter_path = 'brand__organization'

    def get_queryset(self):
        qs = super().get_queryset()
        brand = self.request.query_params.get('brand')
        if brand:
            qs = qs.filter(brand__brand_id=brand)
        return qs.select_related('brand', 'sampling_run')


class KnowledgeGraphViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    queryset = KnowledgeGraphEdge.objects.all()
    serializer_class = KnowledgeGraphEdgeSerializer
    permission_classes = _perms
    org_filter_path = 'sampling_run__decision_space__brand__organization'

    def get_queryset(self):
        qs = super().get_queryset()
        for param, field in [
            ('source_name', 'source_name__iexact'),
            ('target_name', 'target_name__iexact'),
            ('relationship', 'relationship__iexact'),
            ('source_type', 'source_type__iexact'),
        ]:
            val = self.request.query_params.get(param)
            if val:
                qs = qs.filter(**{field: val})
        return qs

    @action(detail=False, methods=['get'], url_path='brand/(?P<brand_name>[^/.]+)')
    def graph_for_brand(self, request, brand_name=None):
        edges = KnowledgeGraphEdge.objects.filter(
            Q(source_name__iexact=brand_name) | Q(target_name__iexact=brand_name)
        )
        serializer = self.get_serializer(edges, many=True)
        return Response(serializer.data)


# ── Custom API views ─────────────────────────────────────────────────────

@api_view(['GET'])
@permission_classes(_perms)
def citations_list(request):
    """GET /api/intelligence/citations/?brand=X&domain=Y"""
    qs = CitationExtract.objects.all()
    brand = request.query_params.get('brand')
    domain = request.query_params.get('domain')
    if brand:
        qs = qs.filter(
            Q(cited_brand__iexact=brand) |
            Q(response_intelligence__sampling_execution__sampling_run__decision_space__brand__name__iexact=brand)
        )
    if domain:
        qs = qs.filter(domain__icontains=domain)
    qs = qs.order_by('-created_at')[:200]
    return Response(CitationExtractSerializer(qs, many=True).data)


@api_view(['GET'])
@permission_classes(_perms)
def brand_intelligence_summary(request, brand_id):
    brand = get_object_or_404(Brand, brand_id=brand_id)

    # Latest competitive snapshot
    latest_snapshot = CompetitiveSnapshot.objects.filter(brand=brand).order_by('-created_at').first()

    # Share of voice averages across all ResponseIntelligence for this brand
    ris = ResponseIntelligence.objects.filter(
        sampling_execution__sampling_run__decision_space__brand=brand
    )
    sov_agg = defaultdict(list)
    for ri in ris.values_list('share_of_voice', flat=True):
        if isinstance(ri, dict):
            for k, v in ri.items():
                sov_agg[k].append(v)
    sov_avg = {k: round(sum(v) / len(v), 2) for k, v in sov_agg.items()}

    # Top competitors by mention count
    top_competitors = list(
        BrandMention.objects.filter(
            response_intelligence__in=ris,
            is_known_competitor=True,
        ).values('brand_name').annotate(
            total_mentions=Count('id')
        ).order_by('-total_mentions')[:10]
    )

    # Knowledge graph stats
    edges = KnowledgeGraphEdge.objects.filter(
        Q(source_name__iexact=brand.name) | Q(target_name__iexact=brand.name)
    )
    edge_count = edges.count()
    top_relationships = list(
        edges.values('relationship').annotate(cnt=Count('id')).order_by('-cnt')[:5]
    )

    # Recent sentiment trends
    recent_mentions = BrandMention.objects.filter(
        response_intelligence__in=ris,
        is_target_brand=True,
    ).order_by('-response_intelligence__processed_at')[:50]
    sentiment_counts = Counter(m.sentiment for m in recent_mentions)

    # Citation stats
    brand_citations = CitationExtract.objects.filter(response_intelligence__in=ris)
    citation_count = brand_citations.count()
    top_cited_domains = list(
        brand_citations.exclude(domain='').values('domain').annotate(
            count=Count('id')
        ).order_by('-count')[:10]
    )

    return Response({
        'brand_id': brand.brand_id,
        'brand_name': brand.name,
        'citation_count': citation_count,
        'top_cited_domains': top_cited_domains,
        'latest_snapshot': CompetitiveSnapshotSerializer(latest_snapshot).data if latest_snapshot else None,
        'share_of_voice_avg': sov_avg,
        'top_competitors': top_competitors,
        'knowledge_graph': {
            'edge_count': edge_count,
            'top_relationships': top_relationships,
        },
        'sentiment_trends': dict(sentiment_counts),
    })


@api_view(['GET'])
@permission_classes(_perms)
def run_intelligence(request, run_id):
    sampling_run = get_object_or_404(SamplingRun, id=run_id)

    ris = ResponseIntelligence.objects.filter(
        sampling_execution__sampling_run=sampling_run
    ).prefetch_related('mentions')

    # Aggregated share of voice
    sov_agg = defaultdict(list)
    for ri in ris:
        if isinstance(ri.share_of_voice, dict):
            for k, v in ri.share_of_voice.items():
                sov_agg[k].append(v)
    sov_avg = {k: round(sum(v) / len(v), 2) for k, v in sov_agg.items()}

    # Brand mention breakdown
    mention_breakdown = list(
        BrandMention.objects.filter(
            response_intelligence__in=ris
        ).values('brand_name', 'sentiment', 'role').annotate(
            count=Count('id')
        ).order_by('-count')
    )

    # Competitive snapshot
    snapshot = CompetitiveSnapshot.objects.filter(sampling_run=sampling_run).first()

    return Response({
        'run_id': str(sampling_run.id),
        'responses': ResponseIntelligenceSerializer(ris, many=True).data,
        'share_of_voice_avg': sov_avg,
        'mention_breakdown': mention_breakdown,
        'competitive_snapshot': CompetitiveSnapshotSerializer(snapshot).data if snapshot else None,
    })


@api_view(['GET'])
@permission_classes(_perms)
def knowledge_graph_data(request, brand_id):
    brand = get_object_or_404(Brand, brand_id=brand_id)

    edges = KnowledgeGraphEdge.objects.filter(
        Q(source_name__iexact=brand.name) | Q(target_name__iexact=brand.name)
    )

    # Build nodes and edges for frontend visualization
    node_map = {}  # name -> {id, name, type, size}
    edge_list = []

    for e in edges:
        for name, ntype in [(e.source_name, e.source_type), (e.target_name, e.target_type)]:
            if name not in node_map:
                node_map[name] = {'id': name, 'name': name, 'type': ntype, 'size': 0}
            node_map[name]['size'] += e.observation_count

        edge_list.append({
            'source': e.source_name,
            'target': e.target_name,
            'relationship': e.relationship,
            'weight': e.weight,
        })

    return Response({
        'brand_id': brand.brand_id,
        'brand_name': brand.name,
        'nodes': list(node_map.values()),
        'edges': edge_list,
    })
