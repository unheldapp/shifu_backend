"""
Citation Intelligence Service

Extracts, categorizes, and analyzes citation URLs from scan executions.
Answers: WHERE does AI get its information? What sources drive brand recommendations?

Three phases:
1. Extract & Deduplicate — Pull all citation URLs from scan metadata
2. Classify — Categorize each domain/URL by source type
3. Analyze — Generate insights per category, brand, and source type
"""

import re
import logging
from collections import Counter, defaultdict
from urllib.parse import urlparse
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Q, F
from django.utils import timezone

from .models import (
    CategoryScan,
    CategoryScanExecution,
    CategoryBrandMention,
    CitationSource,
    CitationInstance,
)

logger = logging.getLogger(__name__)


# ── Domain Classification Rules ──────────────────────────────────────────────

# Maps domain patterns → (source_type, source_subtype)
# Order matters: first match wins
DOMAIN_RULES = [
    # E-commerce / Marketplace
    (r'amazon\.(in|com)', 'ecommerce', 'marketplace'),
    (r'flipkart\.com', 'ecommerce', 'marketplace'),
    (r'nykaa\.com', 'ecommerce', 'beauty_marketplace'),
    (r'purplle\.com', 'ecommerce', 'beauty_marketplace'),
    (r'myntra\.com', 'ecommerce', 'fashion_marketplace'),
    (r'smytten\.com', 'ecommerce', 'beauty_marketplace'),
    (r'(shopify|store|shop)\.\w+', 'ecommerce', 'brand_store'),
    (r'apollopharmacy\.in', 'ecommerce', 'pharmacy'),
    (r'zeelabpharmacy\.com', 'ecommerce', 'pharmacy'),
    (r'dawaadost\.com', 'ecommerce', 'pharmacy'),
    (r'1mg\.com', 'ecommerce', 'pharmacy'),
    (r'netmeds\.com', 'ecommerce', 'pharmacy'),
    (r'pharmeasy\.in', 'ecommerce', 'pharmacy'),

    # Deal / Coupon / Cashback
    (r'(dealnxt|hotdeals360|couponzinsider|cashkaro|saveplus|grabon)', 'deals', 'coupon_cashback'),

    # Video
    (r'youtube\.com', 'video', 'youtube'),
    (r'youtu\.be', 'video', 'youtube'),

    # Social Media
    (r'instagram\.com', 'social', 'instagram'),
    (r'(reddit|twitter|x)\.com', 'social', 'forum'),
    (r'quora\.com', 'social', 'qa_forum'),

    # News / Media (India)
    (r'(hindustantimes|timesofindia|ndtv|indianexpress|livemint|thehindu)', 'news', 'mainstream_india'),
    (r'(economictimes|businessstandard|moneycontrol)', 'news', 'business_india'),
    (r'(healthshots|onlymyhealth)', 'news', 'health_india'),

    # Women's / Lifestyle Media
    (r'(idiva|femina|cosmopolitan|vogue|elle|grazia|bazaar)', 'media', 'womens_lifestyle'),
    (r'(herzindagi|thebridalbox|lbb)', 'media', 'womens_lifestyle_india'),
    (r'(whowhatwear|allure|byrdie|refinery29|glamour)', 'media', 'beauty_international'),
    (r'(gq|menshealth|mensxp)', 'media', 'mens_lifestyle'),

    # Beauty / Skincare Blogs
    (r'(beautyinyou|makeupadda|skincarevilla|glowwithdeepna|bhartibeauty)', 'blog', 'beauty_blog_india'),
    (r'(brightglowhub|allurecosmetics|zigzacmania|minimalchicessential)', 'blog', 'beauty_blog_india'),
    (r'(purebubblesskincare|planashleygo|drskinandyou|doctorspot)', 'blog', 'beauty_blog_india'),
    (r'(newthingashwini|lilymin|promptprofit|reviewnexus)', 'blog', 'review_blog'),
    (r'(toireviews|sugermint|myownpoint)', 'blog', 'review_blog'),

    # Trade / B2B
    (r'(dial4trade|indiamart|tradeindia|exportersindia)', 'trade', 'b2b_directory'),
    (r'(artikmart)', 'trade', 'b2b_directory'),

    # Brand Official Sites (will be enriched per brand)
    (r'(cetaphil|neutrogena|himalaya|mamaearth|minimalist|lorealparis)', 'brand', 'brand_official'),
    (r'(plumgoodness|dotandkey|dermaco|thederma|biotique|nivea)', 'brand', 'brand_official'),
    (r'(lakme|olay|garnier|vaseline|ponds|johnsons)', 'brand', 'brand_official'),

    # Medical / Dermatology
    (r'(dermatolog|healthline|webmd|mayoclinic|acne\.org)', 'medical', 'health_authority'),
    (r'(clearskin|skinclinic|laserclinic|drskin)', 'medical', 'clinic'),

    # Wiki / Reference
    (r'wikipedia\.org', 'reference', 'encyclopedia'),

    # Aggregator / Comparison
    (r'(comparecamp|versus|smartprix|bestcheck|bestreviews)', 'aggregator', 'comparison'),
    (r'clariv\.in', 'aggregator', 'product_comparison'),

    # Indian e-commerce (smaller)
    (r'(bigbasket|jiomart|meesho|snapdeal|shopclues)', 'ecommerce', 'marketplace'),
    (r'(biggmart|allwellbuy|amazingfinds|bahraichkart|beautynock)', 'ecommerce', 'small_retailer'),
    (r'(bhrumbhrum|beautydeals|beautyfide|artikmart)', 'ecommerce', 'small_retailer'),
    (r'(india\.wildoak|bestindian|choicemart)', 'ecommerce', 'small_retailer'),

    # Blogspot / personal blogs
    (r'blogspot\.com', 'blog', 'personal_blog'),
    (r'(wordpress\.com|medium\.com|substack\.com)', 'blog', 'personal_blog'),

    # Beauty / skincare content sites (catch broader patterns)
    (r'(beauty|skin|glow|cosmetic|makeup)', 'blog', 'beauty_blog'),
    (r'(review|best|top\d|guide)', 'blog', 'review_blog'),

    # Brand official sites (broader catch)
    (r'(organicharvest|themomsco|bluenectar|buddhanatural|biossance)', 'brand', 'brand_official'),
    (r'(chapstick|bustle|axe\.com|100percentpure)', 'brand', 'brand_official'),

    # Lifestyle / women's (broader)
    (r'(cismis|clothedup|lifestyle|women|girl|lady|bride|mom)', 'media', 'womens_lifestyle_india'),

    # Trade / wholesale
    (r'(alibaba|imimg|indiamart)', 'trade', 'b2b_directory'),
]

# Compiled patterns
_COMPILED_RULES = [(re.compile(pattern, re.IGNORECASE), stype, subtype)
                    for pattern, stype, subtype in DOMAIN_RULES]


def classify_domain(domain: str) -> tuple[str, str]:
    """Classify a domain into (source_type, source_subtype)."""
    clean = domain.lower().replace('www.', '')
    for pattern, stype, subtype in _COMPILED_RULES:
        if pattern.search(clean):
            return stype, subtype
    return 'other', 'unknown'


def classify_url(url: str) -> dict:
    """
    Classify a URL and extract structured metadata.
    Returns: {domain, source_type, source_subtype, path_hints}
    """
    try:
        parsed = urlparse(url)
        domain = parsed.netloc.lower().replace('www.', '')
        path = parsed.path.lower()
    except Exception:
        return {'domain': '', 'source_type': 'other', 'source_subtype': 'unknown', 'path_hints': []}

    source_type, source_subtype = classify_domain(domain)

    # Extract path hints (useful for understanding content type)
    path_hints = []
    if '/review' in path or '/best-' in path:
        path_hints.append('review')
    if '/buy' in path or '/product' in path or '/dp/' in path:
        path_hints.append('product_page')
    if '/blog' in path or '/article' in path:
        path_hints.append('article')
    if '/video' in path or '/watch' in path:
        path_hints.append('video')
    if any(y in path for y in ['/2024/', '/2025/', '/2026/']):
        path_hints.append('dated_content')

    return {
        'domain': domain,
        'source_type': source_type,
        'source_subtype': source_subtype,
        'path_hints': path_hints,
    }


# ── Phase 1: Extract & Store Citations ───────────────────────────────────────

def extract_citations_from_scan(scan_id: str) -> dict:
    """
    Extract all citation URLs from a scan's executions and store them.
    Returns summary stats.
    """
    scan = CategoryScan.objects.get(id=scan_id)
    executions = scan.executions.filter(
        status='completed',
        metadata__isnull=False,
    ).exclude(metadata={})

    created_sources = 0
    created_instances = 0
    skipped = 0

    for execution in executions:
        citations = (execution.metadata or {}).get('citations', [])
        if not citations:
            continue

        # Deduplicate URLs within this execution
        seen = set()
        for url in citations:
            url_clean = url.split('?utm_source=')[0]  # Strip OpenAI tracking
            if url_clean in seen:
                continue
            seen.add(url_clean)

            classification = classify_url(url_clean)

            # Get or create CitationSource (domain-level)
            source, src_created = CitationSource.objects.get_or_create(
                domain=classification['domain'],
                defaults={
                    'source_type': classification['source_type'],
                    'source_subtype': classification['source_subtype'],
                }
            )
            if src_created:
                created_sources += 1

            # Create CitationInstance (URL-level, tied to execution)
            _, inst_created = CitationInstance.objects.get_or_create(
                execution=execution,
                url=url_clean[:2000],
                defaults={
                    'source': source,
                    'scan': scan,
                    'category': scan.category,
                }
            )
            if inst_created:
                created_instances += 1
            else:
                skipped += 1

    logger.info(
        f"Scan {scan_id}: {created_sources} new sources, "
        f"{created_instances} new instances, {skipped} skipped"
    )
    return {
        'scan_id': str(scan_id),
        'category': scan.category.display_name,
        'sources_created': created_sources,
        'instances_created': created_instances,
        'skipped': skipped,
    }


def extract_citations_all_scans() -> list[dict]:
    """Extract citations from ALL scans that have citation data."""
    results = []
    scans = CategoryScan.objects.filter(
        status='completed',
        executions__metadata__isnull=False,
    ).distinct()

    for scan in scans:
        result = extract_citations_from_scan(str(scan.id))
        results.append(result)

    return results


# ── Phase 2: Analyze Citations ───────────────────────────────────────────────

def get_source_landscape(category_id: str = None) -> dict:
    """
    Analyze the citation source landscape.
    Returns breakdown by source type, top domains, and insights.
    """
    qs = CitationInstance.objects.all()
    if category_id:
        qs = qs.filter(category_id=category_id)

    total = qs.count()
    if total == 0:
        return {'total_citations': 0, 'message': 'No citations found'}

    # Source type breakdown
    type_counts = (
        qs.values('source__source_type')
        .annotate(count=Count('id'))
        .order_by('-count')
    )
    type_breakdown = {
        item['source__source_type']: {
            'count': item['count'],
            'pct': round(item['count'] / total * 100, 1),
        }
        for item in type_counts
    }

    # Subtype breakdown
    subtype_counts = (
        qs.values('source__source_type', 'source__source_subtype')
        .annotate(count=Count('id'))
        .order_by('-count')
    )
    subtype_breakdown = [
        {
            'type': item['source__source_type'],
            'subtype': item['source__source_subtype'],
            'count': item['count'],
            'pct': round(item['count'] / total * 100, 1),
        }
        for item in subtype_counts
    ]

    # Top domains
    domain_counts = (
        qs.values('source__domain', 'source__source_type')
        .annotate(count=Count('id'))
        .order_by('-count')[:30]
    )
    top_domains = [
        {
            'domain': item['source__domain'],
            'type': item['source__source_type'],
            'count': item['count'],
            'pct': round(item['count'] / total * 100, 1),
        }
        for item in domain_counts
    ]

    return {
        'total_citations': total,
        'unique_domains': qs.values('source__domain').distinct().count(),
        'type_breakdown': type_breakdown,
        'subtype_breakdown': subtype_breakdown,
        'top_domains': top_domains,
    }


def get_category_citation_comparison() -> list[dict]:
    """Compare citation patterns across categories."""
    categories = (
        CitationInstance.objects
        .values('category__display_name', 'category_id')
        .annotate(total=Count('id'))
        .order_by('-total')
    )

    results = []
    for cat in categories:
        cat_qs = CitationInstance.objects.filter(category_id=cat['category_id'])
        type_counts = dict(
            cat_qs.values_list('source__source_type')
            .annotate(c=Count('id'))
            .values_list('source__source_type', 'c')
        )
        total = cat['total']
        results.append({
            'category': cat['category__display_name'],
            'total_citations': total,
            'unique_domains': cat_qs.values('source__domain').distinct().count(),
            'type_mix': {
                k: round(v / total * 100, 1)
                for k, v in sorted(type_counts.items(), key=lambda x: -x[1])
            },
        })

    return results


def get_brand_citation_analysis(category_id: str = None) -> list[dict]:
    """
    Correlate brands with citation sources.
    Which brands appear in responses that cite which sources?
    """
    # Get executions with citations
    exec_qs = CategoryScanExecution.objects.filter(
        status='completed',
        citation_instances__isnull=False,
    ).distinct()

    if category_id:
        exec_qs = exec_qs.filter(scan__category_id=category_id)

    # Build execution → brands mapping
    exec_brands = defaultdict(set)
    mentions = CategoryBrandMention.objects.filter(
        execution__in=exec_qs
    ).values_list('execution_id', 'brand_name')

    for exec_id, brand in mentions:
        exec_brands[exec_id].add(brand)

    # Build execution → source types mapping
    exec_sources = defaultdict(set)
    instances = CitationInstance.objects.filter(
        execution__in=exec_qs
    ).values_list('execution_id', 'source__source_type', 'source__domain')

    for exec_id, stype, domain in instances:
        exec_sources[exec_id].add((stype, domain))

    # Correlate: brand → source types
    brand_sources = defaultdict(lambda: defaultdict(int))
    brand_domains = defaultdict(lambda: defaultdict(int))
    brand_total = defaultdict(int)

    for exec_id, brands in exec_brands.items():
        sources = exec_sources.get(exec_id, set())
        for brand in brands:
            brand_total[brand] += 1
            for stype, domain in sources:
                brand_sources[brand][stype] += 1
                brand_domains[brand][domain] += 1

    # Format results
    results = []
    for brand in sorted(brand_total, key=lambda b: -brand_total[b])[:30]:
        total = brand_total[brand]
        top_types = sorted(brand_sources[brand].items(), key=lambda x: -x[1])[:5]
        top_doms = sorted(brand_domains[brand].items(), key=lambda x: -x[1])[:5]
        results.append({
            'brand': brand,
            'responses_with_citations': total,
            'top_source_types': [
                {'type': t, 'count': c, 'pct': round(c / total * 100, 1)}
                for t, c in top_types
            ],
            'top_domains': [
                {'domain': d, 'count': c}
                for d, c in top_doms
            ],
        })

    return results


def generate_citation_insights(category_id: str = None) -> dict:
    """
    Generate actionable insights from citation analysis.
    This is the high-level summary that drives content strategy.
    """
    landscape = get_source_landscape(category_id)
    if landscape.get('total_citations', 0) == 0:
        return {'insights': [], 'message': 'No citation data available'}

    insights = []
    type_breakdown = landscape.get('type_breakdown', {})
    total = landscape['total_citations']

    # Insight 1: Dominant source type
    if type_breakdown:
        top_type = max(type_breakdown, key=lambda k: type_breakdown[k]['count'])
        top_pct = type_breakdown[top_type]['pct']
        insights.append({
            'type': 'dominant_source',
            'severity': 'high' if top_pct > 40 else 'medium',
            'title': f'AI relies heavily on {top_type} sources ({top_pct}%)',
            'detail': (
                f'{top_type} sources account for {top_pct}% of all citations. '
                f'Brands that are well-represented on {top_type} platforms have '
                f'a structural advantage in AI recommendations.'
            ),
            'action': f'Prioritize {top_type} presence for brand visibility in AI.',
        })

    # Insight 2: Blog/media influence
    blog_pct = type_breakdown.get('blog', {}).get('pct', 0)
    media_pct = type_breakdown.get('media', {}).get('pct', 0)
    editorial_pct = blog_pct + media_pct
    if editorial_pct > 20:
        insights.append({
            'type': 'editorial_influence',
            'severity': 'high',
            'title': f'Editorial content drives {editorial_pct}% of AI citations',
            'detail': (
                f'Blogs ({blog_pct}%) and media ({media_pct}%) together account for '
                f'{editorial_pct}% of citations. AI models heavily weight editorial '
                f'reviews and listicles when recommending products.'
            ),
            'action': 'Invest in PR outreach, sponsored reviews, and editorial partnerships.',
        })

    # Insight 3: E-commerce citations
    ecom_pct = type_breakdown.get('ecommerce', {}).get('pct', 0)
    if ecom_pct > 10:
        insights.append({
            'type': 'ecommerce_signal',
            'severity': 'medium',
            'title': f'E-commerce listings are {ecom_pct}% of AI sources',
            'detail': (
                f'Product pages from marketplaces (Nykaa, Purplle, Amazon) are cited '
                f'{ecom_pct}% of the time. Well-optimized product descriptions and '
                f'reviews on these platforms influence AI recommendations.'
            ),
            'action': 'Optimize marketplace listings with keyword-rich descriptions and encourage reviews.',
        })

    # Insight 4: Deals/coupon sites
    deals_pct = type_breakdown.get('deals', {}).get('pct', 0)
    if deals_pct > 5:
        insights.append({
            'type': 'deals_noise',
            'severity': 'low',
            'title': f'Deal/coupon sites account for {deals_pct}% of citations',
            'detail': (
                f'Sites like CashKaro, DealNxt, CouponZinsider make up {deals_pct}% '
                f'of citations. These are low-authority sources that may dilute brand '
                f'positioning toward "cheap" rather than "quality".'
            ),
            'action': 'Monitor deal site presence; ensure brand messaging isn\'t diluted by discount framing.',
        })

    # Insight 5: Source concentration
    top_domains = landscape.get('top_domains', [])
    if top_domains:
        top3_pct = sum(d['pct'] for d in top_domains[:3])
        if top3_pct > 30:
            names = ', '.join(d['domain'] for d in top_domains[:3])
            insights.append({
                'type': 'source_concentration',
                'severity': 'high',
                'title': f'Top 3 domains account for {top3_pct}% of all citations',
                'detail': (
                    f'{names} together drive {top3_pct}% of AI citations. '
                    f'Being featured on these specific platforms has outsized impact '
                    f'on AI brand visibility.'
                ),
                'action': f'Prioritize content/listings on {names}.',
            })

    return {
        'total_citations': total,
        'unique_domains': landscape['unique_domains'],
        'insights': insights,
        'landscape': landscape,
    }
