"""
Onboard ClayCo — Japanese-inspired skincare brand from India.
Website: https://clayco.in/

Steps:
  1. Create Brand record
  2. Run enrichment (AI research, competitor discovery, profile fill, decision space)
  3. NO prompt generation — just brand + enrichment
"""
import os
import sys
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.contrib.auth.models import User
from app.brand.models import Brand
from app.brand.services import BrandEnrichmentService

print("=" * 80)
print("  CLAYCO BRAND ONBOARDING — ENRICHMENT ONLY")
print("=" * 80)

# ── Step 0: Admin user ──────────────────────────────────────────────────
admin_user, _ = User.objects.get_or_create(
    username='admin',
    defaults={'email': 'admin@example.com', 'is_staff': True, 'is_superuser': True},
)
print(f"\n✓ Admin user: {admin_user.username}")

# ── Step 1: Create Brand ────────────────────────────────────────────────
print("\n" + "=" * 80)
print("[STEP 1] CREATING BRAND: ClayCo")
print("=" * 80)

brand, created = Brand.objects.get_or_create(
    brand_id='clayco',
    defaults={
        'name': 'ClayCo',
        'slug': 'clayco',
        'industry': 'retail',           # closest match — skincare/beauty/retail
        'company_size': 'startup',
        'pricing_tier': 'mid',          # Rs 799–999 range, mid-range skincare
        'country': 'India',
        'website': 'https://clayco.in/',
        'description': (
            'ClayCo is an Indian skincare brand specializing in Japanese-inspired '
            'face care products. Their "Rituals of Japan" line features ingredients '
            'like matcha, rice, sake, cica, ginseng, and ceramides. Products include '
            'enzyme scrubs, sunscreens, serums, sleep masks, sheet masks, and lip care. '
            'Vegan, cruelty-free, FDA certified, suitable for all skin types. '
            'Priced affordably at Rs 799–999.'
        ),
        'onboarding_status': 'active',
        'target_markets': ['B2C'],
        'specific_category': 'Japanese-inspired skincare',
        'key_products': [
            'Matcha Enzyme Scrub with AHA & BHA',
            'Ultralight Fluid Sunscreen SPF 50+ PA++++',
            'Sake Glass Glow Mist with Vegan PDRN',
            'Rice & Ceramide Collagen Sheet Mask with PDRN',
            'Sakura Lip Mask with PDRN & Peptide',
            'Ginseng Cica Eye Cream with 0.15% Retinal',
            'Cica Microneedling Exosome Serum',
            'Hydrating Rice & Ceramide Moisturiser with Exosomes',
            'Exfoliating Azuki Beans & Koji Rice Foaming Enzyme Powder',
            'Hyperpigmentation Mushroom Complex Serum with Tranexamic Acid',
            'Brightening Rice & Sake Sleep Mask with Vitamin C',
            'Sunglaze Sunscreen SPF 50+ PA++++ with Probiotic & Ceramides',
            'Detan Rice Pack with AHA & BHA',
        ],
        'brand_aliases': ['ClayCo', 'clayco', 'Clay Co', 'ClayClan'],
        'created_by': admin_user,
    },
)

if created:
    print(f"✓ Brand created: {brand.name}")
else:
    print(f"✓ Brand already exists: {brand.name}")

print(f"  Brand ID:   {brand.brand_id}")
print(f"  Industry:   {brand.industry}")
print(f"  Category:   {brand.specific_category}")
print(f"  Country:    {brand.country}")
print(f"  Website:    {brand.website}")
print(f"  Products:   {len(brand.key_products)} items")
print(f"  Markets:    {brand.target_markets}")

# ── Step 2: Run Enrichment Pipeline ─────────────────────────────────────
print("\n" + "=" * 80)
print("[STEP 2] RUNNING ENRICHMENT PIPELINE")
print("=" * 80)
print("\n  1. AI Brand Research (web search → structured profile)")
print("  2. Region-aware Competitor Discovery")
print("  3. Fill Brand Profile (value proposition, audience)")
print("  4. Auto-create Decision Space (stages + dimensions)")
print("  ⚠ NO prompt generation — just enrichment\n")

enrichment_service = BrandEnrichmentService()

try:
    summary = enrichment_service.enrich_brand(brand)

    print("\n" + "=" * 80)
    print("ENRICHMENT RESULTS")
    print("=" * 80)

    print(f"\n✓ Steps completed: {', '.join(summary['steps_completed'])}")

    # Research results
    if 'research' in summary:
        r = summary['research']
        print(f"\n[Brand Research]")
        print(f"  Summary:         {r.get('brand_summary', 'N/A')[:120]}...")
        print(f"  Products found:  {r.get('products_found', 0)}")
        print(f"  Buyer concerns:  {r.get('buyer_concerns', 0)}")

    # Competitors
    if 'competitors' in summary:
        comps = summary['competitors']
        print(f"\n[Competitors Discovered] ({len(comps)} total)")
        for i, name in enumerate(comps[:12], 1):
            print(f"    {i:2d}. {name}")
        if len(comps) > 12:
            print(f"    ... and {len(comps) - 12} more")

    # Decision space
    if 'decision_space' in summary:
        ds = summary['decision_space']
        print(f"\n[Decision Space]")
        print(f"  Status:     {ds.get('status', 'N/A')}")
        print(f"  Space ID:   {ds.get('id', 'N/A')}")
        print(f"  Version:    {ds.get('version', 'N/A')}")
        print(f"  Stages:     {ds.get('stages', 0)}")
        print(f"  Dimensions: {ds.get('dimensions', 0)}")
        print(f"  Competitors added: {ds.get('competitors_added', 0)}")

    # Errors
    if summary.get('errors'):
        print(f"\n⚠ Errors:")
        for err in summary['errors']:
            print(f"  - {err}")

    # Show enriched brand profile
    brand.refresh_from_db()
    print(f"\n" + "=" * 80)
    print("ENRICHED BRAND PROFILE")
    print("=" * 80)
    print(f"\n  Name:              {brand.name}")
    print(f"  Value Proposition: {(brand.value_proposition or 'N/A')[:150]}")
    print(f"  Primary Audience:  {(brand.primary_audience or 'N/A')[:150]}")
    print(f"  Pricing Tier:      {brand.pricing_tier}")
    print(f"  Enrichment Status: {brand.enrichment_status}")

    if brand.ai_enrichment:
        ai = brand.ai_enrichment
        print(f"\n  [AI Intelligence]")
        print(f"    Brand Summary:     {(ai.get('brand_summary', ''))[:120]}...")
        print(f"    Market Position:   {ai.get('market_position', 'N/A')}")
        diffs = ai.get('key_differentiators', [])
        if diffs:
            print(f"    Differentiators:")
            for d in diffs[:6]:
                print(f"      - {d}")
        concerns = ai.get('buyer_concerns', [])
        if concerns:
            print(f"    Buyer Concerns:")
            for c in concerns[:6]:
                print(f"      - {c}")
        themes = ai.get('review_themes', [])
        if themes:
            print(f"    Review Themes:")
            for t in themes[:6]:
                print(f"      - {t}")

    # Show stages + dimensions
    from app.decisionspace.models import DecisionSpace, DecisionStage, DecisionDimension, CompetitorContext
    space = DecisionSpace.objects.filter(brand=brand, is_active=True).first()
    if space:
        print(f"\n" + "=" * 80)
        print("DECISION SPACE STRUCTURE")
        print("=" * 80)
        for stage in space.stages.order_by('order'):
            dims = stage.dimensions.all()
            print(f"\n  Stage {stage.order}: {stage.name}")
            if stage.description:
                print(f"    {stage.description[:100]}")
            for dim in dims:
                print(f"      • {dim.name} (weight: {dim.weight})")
                if dim.description:
                    print(f"        {dim.description[:80]}")

        comps = CompetitorContext.objects.filter(decision_space=space)
        if comps.exists():
            print(f"\n  [Competitors in Decision Space]")
            for c in comps:
                print(f"    - {c.name} ({c.competitor_type})")

    print(f"\n" + "=" * 80)
    print("✅ ClayCo onboarding complete! (enrichment only, no prompts)")
    print("=" * 80)
    print(f"\nNext: run prompt generation separately when ready.")

except Exception as e:
    print(f"\n✗ ERROR: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

