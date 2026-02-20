"""
Brand Intelligence Report API views.
Public endpoints (AllowAny) for brand search, report, and comparison.
"""
import logging
from collections import Counter, defaultdict
from decimal import Decimal

from django.db.models import Q, Max, Sum, Count, Avg, F, Subquery, OuterRef
from django.shortcuts import get_object_or_404
from rest_framework import views, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from .models import (
    CategoryProfile,
    CategoryScan,
    CategoryBrandIndex,
    CategoryBrandMention,
    CategoryScanExecution,
    CitationSource,
    CitationInstance,
)

logger = logging.getLogger(__name__)


def _get_latest_scan_ids():
    """Return dict {category_id: latest_completed_scan_id}."""
    subs = CategoryProfile.objects.filter(level='subcategory', is_active=True)
    result = {}
    for sub in subs:
        scan = sub.scans.filter(status='completed').order_by('-created_at').first()
        if scan:
            result[sub.pk] = scan.pk
    return result


def _get_brand_indices_latest(brand_name, scan_map=None):
    """Get brand indices from latest scan of each category."""
    if scan_map is None:
        scan_map = _get_latest_scan_ids()
    scan_ids = list(scan_map.values())
    return CategoryBrandIndex.objects.filter(
        scan_id__in=scan_ids,
        brand_name__iexact=brand_name,
    ).select_related('category', 'scan')


def _get_competitors(brand_name, brand_indices):
    """Extract top competitors from co_occurring_brands across all categories."""
    competitor_counts = Counter()
    for idx in brand_indices:
        co = idx.co_occurring_brands or []
        for item in co:
            name = item.get('brand', '') if isinstance(item, dict) else str(item)
            if name and name.lower() != brand_name.lower():
                rate = item.get('co_occurrence_rate', 1) if isinstance(item, dict) else 1
                competitor_counts[name] += rate
    return [name for name, _ in competitor_counts.most_common(5)]


def _compute_ai_score(brand_indices, total_categories, total_citations):
    """Compute AI Visibility Score (0-100)."""
    if not brand_indices:
        return 0

    mention_rates = [float(idx.mention_rate) for idx in brand_indices]
    avg_mr = sum(mention_rates) / len(mention_rates) if mention_rates else 0
    # Max possible MR is 100
    visibility = (avg_mr / 100.0) * 40

    # Trust: recommended_pct
    total_rec = sum(idx.recommended_count for idx in brand_indices)
    total_comp = sum(idx.compared_count for idx in brand_indices)
    total_warn = sum(idx.warned_count for idx in brand_indices)
    total_list = sum(idx.listed_count for idx in brand_indices)
    total_all = total_rec + total_comp + total_warn + total_list
    recommended_pct = (total_rec / total_all) if total_all > 0 else 0
    trust = recommended_pct * 30

    # Breadth
    categories_present = len(brand_indices)
    breadth = (categories_present / total_categories * 20) if total_categories > 0 else 0

    # Citation strength
    citation_strength = min(total_citations / 1000, 1) * 10

    score = visibility + trust + breadth + citation_strength
    return round(min(score, 100), 1)


def _generate_playbook(brand_name, brand_indices, brand_citations, competitor_citations, scan_map):
    """Generate actionable playbook items."""
    playbook = []

    # 1. Citation gaps
    brand_domains = set()
    for ci in brand_citations:
        if hasattr(ci, 'source') and ci.source:
            brand_domains.add(ci.source.domain)

    for comp_name, comp_cites in competitor_citations.items():
        comp_domain_counts = Counter()
        for ci in comp_cites:
            if hasattr(ci, 'source') and ci.source:
                comp_domain_counts[ci.source.domain] += 1
        
        for domain, count in comp_domain_counts.most_common(5):
            brand_count = sum(1 for ci in brand_citations if hasattr(ci, 'source') and ci.source and ci.source.domain == domain)
            if count > 10 and brand_count < 3:
                playbook.append({
                    'priority': 'Critical',
                    'action': f'Get featured on {domain}',
                    'detail': f'{comp_name} has {count} citations from {domain}. You have {brand_count}.',
                    'impact': 'High — this source drives significant AI citations in your category',
                })
                break  # One per competitor

    # 2. Trust gap
    total_rec = sum(idx.recommended_count for idx in brand_indices)
    total_comp = sum(idx.compared_count for idx in brand_indices)
    total_warn = sum(idx.warned_count for idx in brand_indices)
    total_list = sum(idx.listed_count for idx in brand_indices)
    total_all = total_rec + total_comp + total_warn + total_list
    recommended_pct = (total_rec / total_all * 100) if total_all > 0 else 0

    if recommended_pct < 5:
        playbook.append({
            'priority': 'Critical',
            'action': 'Build authority content to move from "compared" to "recommended"',
            'detail': f'Only {recommended_pct:.1f}% of your mentions are recommendations. AI mostly lists or compares you.',
            'impact': 'High — recommended brands get 3-5x more conversions from AI responses',
        })

    # 3. Category gaps
    scan_ids = list(scan_map.values())
    brand_categories = {idx.category.name for idx in brand_indices}
    for idx in brand_indices:
        if float(idx.mention_rate) < 5:
            playbook.append({
                'priority': 'High',
                'action': f'Expand visibility in {idx.category.display_name or idx.category.name}',
                'detail': f'Your mention rate is only {idx.mention_rate}% — you\'re nearly invisible in this category.',
                'impact': 'Medium — expanding into weak categories increases overall AI visibility score',
            })
            if len(playbook) >= 5:
                break

    # 4. Media coverage
    media_citations = [ci for ci in brand_citations if hasattr(ci, 'source') and ci.source and ci.source.source_type == 'media']
    if len(media_citations) == 0:
        playbook.append({
            'priority': 'High',
            'action': 'Invest in PR and editorial partnerships',
            'detail': 'You have zero citations from media/lifestyle publications. AI heavily relies on these sources.',
            'impact': 'High — media sources are the #1 citation type for AI recommendations',
        })

    return playbook[:5]


class BrandSearchView(views.APIView):
    """GET /api/category/dashboard/brands/search/?q=<query>"""
    permission_classes = [AllowAny]

    def get(self, request):
        q = request.query_params.get('q', '').strip()
        if len(q) < 2:
            return Response({'results': []})

        scan_map = _get_latest_scan_ids()
        scan_ids = list(scan_map.values())

        # Search across latest scan indices
        matches = (
            CategoryBrandIndex.objects
            .filter(scan_id__in=scan_ids, brand_name__icontains=q)
            .values('brand_name')
            .annotate(
                categories_present=Count('category', distinct=True),
                total_mentions=Sum('total_mentions'),
                best_mr=Max('mention_rate'),
            )
            .order_by('-best_mr')[:20]
        )

        results = []
        for m in matches:
            # Find best category
            best = (
                CategoryBrandIndex.objects
                .filter(scan_id__in=scan_ids, brand_name__iexact=m['brand_name'])
                .order_by('-mention_rate')
                .select_related('category')
                .first()
            )
            results.append({
                'brand_name': m['brand_name'],
                'categories_present': m['categories_present'],
                'total_mentions': m['total_mentions'] or 0,
                'best_category': (best.category.display_name or best.category.name) if best else '',
                'best_mr': float(m['best_mr'] or 0),
            })

        return Response({'results': results})


class BrandReportView(views.APIView):
    """GET /api/category/dashboard/brands/<brand_name>/report/"""
    permission_classes = [AllowAny]

    def get(self, request, brand_name):
        scan_map = _get_latest_scan_ids()
        brand_indices = list(_get_brand_indices_latest(brand_name, scan_map))
        
        if not brand_indices:
            # Try case-insensitive match
            scan_ids = list(scan_map.values())
            exact = CategoryBrandIndex.objects.filter(
                scan_id__in=scan_ids, brand_name__iexact=brand_name
            ).first()
            if exact:
                brand_name = exact.brand_name
                brand_indices = list(_get_brand_indices_latest(brand_name, scan_map))
            else:
                return Response({'error': f'Brand "{brand_name}" not found.'}, status=404)

        total_categories = len(scan_map)
        competitors = _get_competitors(brand_name, brand_indices)

        # === a) AI SCORE CARD ===
        # Get executions where brand is mentioned for citation lookup
        scan_ids = list(scan_map.values())
        brand_mention_exec_ids = list(
            CategoryBrandMention.objects
            .filter(scan_id__in=scan_ids, brand_name__iexact=brand_name)
            .values_list('execution_id', flat=True)
            .distinct()
        )
        brand_citations = list(
            CitationInstance.objects
            .filter(execution_id__in=brand_mention_exec_ids)
            .select_related('source')
        ) if brand_mention_exec_ids else []

        total_citations = len(brand_citations)
        ai_score = _compute_ai_score(brand_indices, total_categories, total_citations)

        # Overall rank
        all_brands_scores = {}
        all_indices = CategoryBrandIndex.objects.filter(scan_id__in=scan_ids)
        for idx in all_indices:
            bn = idx.brand_name
            if bn not in all_brands_scores:
                all_brands_scores[bn] = []
            all_brands_scores[bn].append(float(idx.mention_rate))
        
        brand_avg_mrs = {bn: sum(mrs) / len(mrs) for bn, mrs in all_brands_scores.items()}
        sorted_brands = sorted(brand_avg_mrs.items(), key=lambda x: -x[1])
        overall_rank = next(
            (i + 1 for i, (bn, _) in enumerate(sorted_brands) if bn.lower() == brand_name.lower()),
            len(sorted_brands)
        )
        total_brands_overall = len(sorted_brands)

        total_mentions = sum(idx.total_mentions for idx in brand_indices)
        categories_present = len(brand_indices)

        # Verdict
        if ai_score >= 60:
            verdict = f"{brand_name} has strong AI visibility. AI actively recommends you across categories."
        elif ai_score >= 30:
            verdict = f"{brand_name} has moderate AI visibility. AI knows you but doesn't consistently recommend you."
        else:
            verdict = f"{brand_name} has weak AI visibility. AI knows you exist but doesn't recommend you."

        scorecard = {
            'ai_score': ai_score,
            'overall_rank': overall_rank,
            'total_brands': total_brands_overall,
            'total_mentions': total_mentions,
            'categories_present': categories_present,
            'total_categories': total_categories,
            'verdict': verdict,
        }

        # === b) CATEGORY HEATMAP ===
        heatmap = []
        for idx in brand_indices:
            total_in_cat = CategoryBrandIndex.objects.filter(scan=idx.scan).count()
            heatmap.append({
                'category': idx.category.display_name or idx.category.name,
                'category_id': str(idx.category.pk),
                'mention_rate': float(idx.mention_rate),
                'rank': idx.rank,
                'total_brands': total_in_cat,
                'share_of_voice': float(idx.share_of_voice),
                'first_mention_share': float(idx.first_mention_share),
            })
        heatmap.sort(key=lambda x: -x['mention_rate'])

        # === c) VISIBILITY GAP ===
        visibility_gap = []
        for idx in brand_indices:
            top_brand = (
                CategoryBrandIndex.objects
                .filter(scan=idx.scan)
                .exclude(brand_name__iexact=brand_name)
                .order_by('-mention_rate')
                .first()
            )
            if top_brand:
                visibility_gap.append({
                    'category': idx.category.display_name or idx.category.name,
                    'brand_mr': float(idx.mention_rate),
                    'top_competitor': top_brand.brand_name,
                    'competitor_mr': float(top_brand.mention_rate),
                    'gap': round(float(top_brand.mention_rate) - float(idx.mention_rate), 2),
                })
        visibility_gap.sort(key=lambda x: -x['gap'])

        # === d) TRUST ANALYSIS ===
        total_rec = sum(idx.recommended_count for idx in brand_indices)
        total_comp = sum(idx.compared_count for idx in brand_indices)
        total_warn = sum(idx.warned_count for idx in brand_indices)
        total_list = sum(idx.listed_count for idx in brand_indices)
        total_all = total_rec + total_comp + total_warn + total_list
        recommended_pct = round((total_rec / total_all * 100), 1) if total_all > 0 else 0
        brand_trust = round(((total_rec - total_warn) / total_all * 100), 1) if total_all > 0 else 0

        # Competitor trust
        competitor_trust = []
        for comp in competitors[:5]:
            comp_indices = list(CategoryBrandIndex.objects.filter(
                scan_id__in=scan_ids, brand_name__iexact=comp
            ))
            c_rec = sum(i.recommended_count for i in comp_indices)
            c_comp = sum(i.compared_count for i in comp_indices)
            c_warn = sum(i.warned_count for i in comp_indices)
            c_list = sum(i.listed_count for i in comp_indices)
            c_total = c_rec + c_comp + c_warn + c_list
            c_trust = round(((c_rec - c_warn) / c_total * 100), 1) if c_total > 0 else 0
            c_rec_pct = round((c_rec / c_total * 100), 1) if c_total > 0 else 0
            competitor_trust.append({
                'name': comp,
                'trust_score': c_trust,
                'recommended_pct': c_rec_pct,
                'recommended': c_rec,
                'compared': c_comp,
                'warned': c_warn,
                'listed': c_list,
            })

        trust_analysis = {
            'brand_trust_score': brand_trust,
            'brand_recommended_pct': recommended_pct,
            'recommended': total_rec,
            'compared': total_comp,
            'warned': total_warn,
            'listed': total_list,
            'competitors': competitor_trust,
        }

        # === e) CITATION SOURCE MAP ===
        type_counts = Counter()
        domain_counts = Counter()
        domain_types = {}
        for ci in brand_citations:
            if ci.source:
                type_counts[ci.source.source_type] += 1
                domain_counts[ci.source.domain] += 1
                domain_types[ci.source.domain] = ci.source.source_type

        type_breakdown = [
            {'type': t, 'count': c, 'pct': round(c / total_citations * 100, 1) if total_citations else 0}
            for t, c in type_counts.most_common()
        ]
        top_domains = [
            {'domain': d, 'type': domain_types.get(d, 'other'), 'count': c}
            for d, c in domain_counts.most_common(15)
        ]

        citation_map = {
            'total_citations': total_citations,
            'type_breakdown': type_breakdown,
            'top_domains': top_domains,
        }

        # === f) COMPETITOR CITATION COMPARISON ===
        competitor_citations_data = {}
        competitor_citation_results = []
        for comp in competitors[:3]:
            comp_exec_ids = list(
                CategoryBrandMention.objects
                .filter(scan_id__in=scan_ids, brand_name__iexact=comp)
                .values_list('execution_id', flat=True)
                .distinct()
            )
            comp_cites = list(
                CitationInstance.objects
                .filter(execution_id__in=comp_exec_ids)
                .select_related('source')
            ) if comp_exec_ids else []
            competitor_citations_data[comp] = comp_cites

            comp_domains = Counter()
            for ci in comp_cites:
                if ci.source:
                    comp_domains[ci.source.domain] += 1

            competitor_citation_results.append({
                'competitor': comp,
                'total_citations': len(comp_cites),
                'top_domains': [
                    {'domain': d, 'count': c}
                    for d, c in comp_domains.most_common(10)
                ],
            })

        # === g) CONTEXT ANALYSIS ===
        mentions = (
            CategoryBrandMention.objects
            .filter(scan_id__in=scan_ids, brand_name__iexact=brand_name)
            .exclude(context_sentence='')
            .order_by('-created_at')[:50]
        )
        context_groups = defaultdict(list)
        for m in mentions:
            key = m.sentiment or 'neutral'
            if len(context_groups[key]) < 4:
                context_groups[key].append({
                    'sentence': m.context_sentence,
                    'role': m.role,
                    'sentiment': m.sentiment,
                })
        context_analysis = [
            {'sentiment': k, 'quotes': v}
            for k, v in context_groups.items()
        ]

        # === h) CO-OCCURRING BRANDS ===
        co_brand_counts = Counter()
        for idx in brand_indices:
            for item in (idx.co_occurring_brands or []):
                name = item.get('brand', '') if isinstance(item, dict) else str(item)
                rate = item.get('co_occurrence_rate', 0) if isinstance(item, dict) else 0
                if name and name.lower() != brand_name.lower():
                    co_brand_counts[name] += rate
        co_occurring = [
            {'brand': name, 'co_occurrence_score': round(score, 2)}
            for name, score in co_brand_counts.most_common(10)
        ]

        # === i) ACTIONABLE PLAYBOOK ===
        playbook = _generate_playbook(
            brand_name, brand_indices, brand_citations, 
            competitor_citations_data, scan_map
        )

        return Response({
            'brand_name': brand_name,
            'scorecard': scorecard,
            'category_heatmap': heatmap,
            'visibility_gap': visibility_gap,
            'trust_analysis': trust_analysis,
            'citation_map': citation_map,
            'competitor_citations': competitor_citation_results,
            'context_analysis': context_analysis,
            'co_occurring_brands': co_occurring,
            'playbook': playbook,
        })


class BrandCompareView(views.APIView):
    """GET /api/category/dashboard/brands/compare/?brands=Brand1,Brand2,Brand3"""
    permission_classes = [AllowAny]

    def get(self, request):
        brands_param = request.query_params.get('brands', '')
        brand_names = [b.strip() for b in brands_param.split(',') if b.strip()][:5]

        if len(brand_names) < 2:
            return Response(
                {'error': 'At least 2 brand names required (comma-separated).'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        scan_map = _get_latest_scan_ids()
        scan_ids = list(scan_map.values())
        total_categories = len(scan_map)

        comparison = []
        for brand_name in brand_names:
            indices = list(
                CategoryBrandIndex.objects
                .filter(scan_id__in=scan_ids, brand_name__iexact=brand_name)
                .select_related('category')
            )
            if not indices:
                comparison.append({
                    'brand_name': brand_name,
                    'found': False,
                })
                continue

            # Compute metrics
            exec_ids = list(
                CategoryBrandMention.objects
                .filter(scan_id__in=scan_ids, brand_name__iexact=brand_name)
                .values_list('execution_id', flat=True).distinct()
            )
            cite_count = CitationInstance.objects.filter(execution_id__in=exec_ids).count() if exec_ids else 0

            ai_score = _compute_ai_score(indices, total_categories, cite_count)

            total_rec = sum(i.recommended_count for i in indices)
            total_comp = sum(i.compared_count for i in indices)
            total_warn = sum(i.warned_count for i in indices)
            total_list = sum(i.listed_count for i in indices)
            total_all = total_rec + total_comp + total_warn + total_list
            trust = round(((total_rec - total_warn) / total_all * 100), 1) if total_all > 0 else 0

            categories = [
                {
                    'name': i.category.display_name or i.category.name,
                    'mention_rate': float(i.mention_rate),
                    'rank': i.rank,
                }
                for i in sorted(indices, key=lambda x: -float(x.mention_rate))
            ]

            comparison.append({
                'brand_name': indices[0].brand_name,  # Use canonical name
                'found': True,
                'ai_score': ai_score,
                'total_mentions': sum(i.total_mentions for i in indices),
                'categories_present': len(indices),
                'avg_mention_rate': round(sum(float(i.mention_rate) for i in indices) / len(indices), 2),
                'trust_score': trust,
                'total_citations': cite_count,
                'recommended_count': total_rec,
                'compared_count': total_comp,
                'warned_count': total_warn,
                'listed_count': total_list,
                'categories': categories,
            })

        return Response({'brands': comparison})
