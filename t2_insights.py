import django, os, json
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.settings'
django.setup()

from app.category.models import CategoryScan, CategoryBrandIndex, CategoryBrandMention, CitationInstance, CitationSource
from collections import Counter, defaultdict
from django.db.models import Count, Avg, Q

# Get the 8 completed T2 scans
t2_scans = CategoryScan.objects.filter(scan_type='deep', status='completed').order_by('-started_at')[:8]

print("="*70)
print("T2 SCAN INSIGHTS — 8 Skincare Categories")
print("="*70)

# 1. BRAND LEADERBOARD PER CATEGORY (top 10)
print("\n\n📊 BRAND LEADERBOARDS (Top 10 per category)")
print("-"*70)

all_brand_scores = defaultdict(lambda: {'categories': 0, 'total_mr': 0, 'total_mentions': 0, 'cats': []})

for scan in t2_scans:
    cat_name = scan.category.display_name
    brands = CategoryBrandIndex.objects.filter(scan=scan).order_by('-mention_rate')[:10]
    print(f"\n🏷️ {cat_name} ({scan.completed_prompts} prompts)")
    for i, b in enumerate(brands, 1):
        medal = ['🥇','🥈','🥉'][i-1] if i<=3 else f'{i:2d}'
        print(f"  {medal} {b.brand_name:25s} MR:{b.mention_rate:5.1f}%  SoV:{b.share_of_voice:5.1f}%  FMS:{b.first_mention_share:5.1f}%  mentions:{b.total_mentions}")
        all_brand_scores[b.brand_name]['categories'] += 1
        all_brand_scores[b.brand_name]['total_mr'] += float(b.mention_rate)
        all_brand_scores[b.brand_name]['total_mentions'] += b.total_mentions
        all_brand_scores[b.brand_name]['cats'].append(cat_name)

# 2. CROSS-CATEGORY BRAND POWER RANKINGS
print("\n\n🏆 CROSS-CATEGORY POWER RANKINGS")
print("-"*70)
print("Brands that dominate across multiple categories:\n")

power = sorted(all_brand_scores.items(), key=lambda x: (-x[1]['categories'], -x[1]['total_mr']))
for brand, data in power[:20]:
    avg_mr = data['total_mr'] / data['categories']
    cats_str = ', '.join(data['cats'][:3])
    if len(data['cats']) > 3:
        cats_str += '...'
    print(f"  {brand:25s}  in {data['categories']}/8 categories  avg MR:{avg_mr:5.1f}%  total mentions:{data['total_mentions']:5d}  [{cats_str}]")

# 3. D2C vs MULTINATIONAL COMPARISON
print("\n\n🇮🇳 D2C vs MULTINATIONAL BRANDS")
print("-"*70)

d2c_brands = ['Minimalist', 'Dot & Key', 'Aqualogica', 'Foxtale', 'Plum', 'Mamaearth', 'mCaffeine', 'The Derma Co.', 'Dermaco', 'WOW Skin Science']
mnc_brands = ['Neutrogena', 'Nivea', "L'Oreal Paris", 'Garnier', 'Olay', 'Cetaphil', 'CeraVe', 'Vaseline', "Pond's", 'The Body Shop']

for label, brand_list in [("Indian D2C", d2c_brands), ("Multinationals", mnc_brands)]:
    print(f"\n{label}:")
    for brand in brand_list:
        indices = CategoryBrandIndex.objects.filter(
            brand_name__iexact=brand,
            scan__in=t2_scans
        )
        if indices.exists():
            cats = indices.count()
            avg_mr = sum(float(b.mention_rate) for b in indices) / cats
            total_m = sum(b.total_mentions for b in indices)
            best = indices.order_by('-mention_rate').first()
            print(f"  {brand:25s}  {cats}/8 cats  avg MR:{avg_mr:5.1f}%  mentions:{total_m:5d}  best: {best.scan.category.display_name} ({best.mention_rate:.1f}%)")
        else:
            print(f"  {brand:25s}  NOT FOUND in T2 data")

# 4. SENTIMENT ANALYSIS
print("\n\n😊 SENTIMENT BREAKDOWN")
print("-"*70)

for scan in t2_scans:
    mentions = CategoryBrandMention.objects.filter(scan=scan)
    sentiments = mentions.values('sentiment').annotate(c=Count('id'))
    total = mentions.count()
    sent_str = ' | '.join(f"{s['sentiment']}:{s['c']}" for s in sentiments)
    print(f"  {scan.category.display_name:25s}  {sent_str}  (total:{total})")

# 5. MENTION ROLES (recommended vs compared vs listed)
print("\n\n🎭 MENTION ROLES — How brands are mentioned")
print("-"*70)

for scan in t2_scans:
    mentions = CategoryBrandMention.objects.filter(scan=scan)
    roles = mentions.values('role').annotate(c=Count('id'))
    total = mentions.count()
    role_str = ' | '.join(f"{r['role']}:{r['c']}" for r in roles.order_by('-c'))
    print(f"  {scan.category.display_name:25s}  {role_str}")

# 6. CITATION INSIGHTS (from T2 data)
print("\n\n📎 CITATION ANALYSIS")
print("-"*70)

try:
    from app.category.citation_service import get_source_landscape, generate_citation_insights
    landscape = get_source_landscape()
    print(f"Total citations: {landscape['total_citations']}")
    print(f"Unique domains: {landscape['unique_domains']}")
    print(f"\nSource types:")
    for stype, data in sorted(landscape['type_breakdown'].items(), key=lambda x: -x[1]['count']):
        print(f"  {stype:15s}  {data['count']:5d}  ({data['pct']}%)")

    insights = generate_citation_insights()
    print(f"\nInsights:")
    for ins in insights.get('insights', []):
        print(f"  [{ins['severity'].upper():6s}] {ins['title']}")
        print(f"          → {ins['action']}")
except Exception as e:
    print(f"Citation analysis error: {e}")

# 7. KEY NUMBERS
print("\n\n📈 KEY NUMBERS")
print("-"*70)
total_mentions = sum(s.total_mentions for s in t2_scans)
total_brands = sum(s.brands_discovered for s in t2_scans)
total_prompts = sum(s.completed_prompts for s in t2_scans)
print(f"  Categories scanned: {t2_scans.count()}")
print(f"  Total prompts: {total_prompts}")
print(f"  Total brands found: {total_brands}")
print(f"  Total mentions: {total_mentions}")
print(f"  Avg mentions/prompt: {total_mentions/total_prompts:.1f}")
