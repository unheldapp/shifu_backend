"""
Step-by-step onboarding for Janitri B2C brand.
Uses the built-in BrandEnrichmentService to go through the full flow:
1. Create Brand
2. Brand Research (AI web search)
3. Competitor Discovery
4. Brand Profile Fill
5. Auto-create Decision Space with Stages, Dimensions, and Prompts

This follows the exact built-in system - no custom logic.
"""
import os
import django
import sys

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.contrib.auth.models import User
from app.brand.models import Brand
from app.brand.services import BrandEnrichmentService

print("=" * 80)
print("JANITRI B2C ONBOARDING - STEP BY STEP")
print("=" * 80)

# Step 0: Create or get admin user
print("\n[STEP 0] Setting up admin user...")
admin_user, _ = User.objects.get_or_create(
    username='admin',
    defaults={'email': 'admin@example.com', 'is_staff': True, 'is_superuser': True}
)
print(f"✓ Admin user ready: {admin_user.username}")

# Step 1: Create Brand
print("\n" + "=" * 80)
print("[STEP 1] CREATING BRAND: Janitri")
print("=" * 80)

brand, created = Brand.objects.get_or_create(
    brand_id='janitri',
    defaults={
        'name': 'Janitri Innovations',
        'slug': 'janitri-innovations',
        'industry': 'healthcare',
        'company_size': 'small',
        'country': 'India',
        'region': 'India',
        'website': 'https://mothers.janitri.in/',
        'description': 'Medical-grade advanced pregnancy monitoring devices and software solutions for hospitals and homes. Featured on Shark Tank India.',
        'onboarding_status': 'active',
        'target_markets': ['B2C'],  # Only B2C for this run
        'specific_category': 'maternal healthcare',
        'key_products': [
            'Baby Monitor (NAVAM)',
            'Fetal Doppler',
            'NST At Home',
            'Smart Ring',
            'Blood Pressure Monitor',
        ],
        'created_by': admin_user
    }
)

if created:
    print(f"✓ Brand created: {brand.name}")
    print(f"  Brand ID: {brand.brand_id}")
    print(f"  Industry: {brand.industry}")
    print(f"  Category: {brand.specific_category}")
    print(f"  Target Markets: {brand.target_markets}")
else:
    print(f"✓ Brand already exists: {brand.name}")
    print(f"  Brand ID: {brand.brand_id}")

# Step 2: Run Full Enrichment Pipeline
print("\n" + "=" * 80)
print("[STEP 2] RUNNING FULL ENRICHMENT PIPELINE")
print("=" * 80)
print("\nThis will execute:")
print("  1. AI Brand Research (web search)")
print("  2. Competitor Discovery (region-aware)")
print("  3. Brand Profile Fill (value proposition, audience)")
print("  4. Auto-create Decision Space with Stages, Dimensions, and Prompts")
print("\nThis may take several minutes...")

enrichment_service = BrandEnrichmentService()

try:
    summary = enrichment_service.enrich_brand(brand)
    
    print("\n" + "=" * 80)
    print("ENRICHMENT COMPLETE!")
    print("=" * 80)
    
    print(f"\n✓ Steps Completed: {', '.join(summary['steps_completed'])}")
    
    if 'research' in summary.get('steps_completed', []):
        research = summary.get('research', {})
        print(f"\n[Research Results]")
        print(f"  Brand Summary: {research.get('brand_summary', 'N/A')[:100]}...")
        print(f"  Products Found: {research.get('products_found', 0)}")
        print(f"  Buyer Concerns: {research.get('buyer_concerns', 0)}")
    
    if 'competitor_discovery' in summary.get('steps_completed', []):
        competitors = summary.get('competitors', [])
        print(f"\n[Competitor Discovery]")
        print(f"  Competitors Found: {len(competitors)}")
        for i, comp in enumerate(competitors[:10], 1):
            print(f"    {i}. {comp}")
        if len(competitors) > 10:
            print(f"    ... and {len(competitors) - 10} more")
    
    if 'decision_space_creation' in summary.get('steps_completed', []):
        space_info = summary.get('decision_space', {})
        print(f"\n[Decision Space]")
        print(f"  Status: {space_info.get('status', 'N/A')}")
        print(f"  Space ID: {space_info.get('id', 'N/A')}")
        print(f"  Version: {space_info.get('version', 'N/A')}")
        print(f"  Stages: {space_info.get('stages', 0)}")
        print(f"  Dimensions: {space_info.get('dimensions', 0)}")
        print(f"  Prompts Generated: {space_info.get('prompts_generated', 0)}")
        print(f"  Competitors Added: {space_info.get('competitors_added', 0)}")
    
    if summary.get('errors'):
        print(f"\n⚠ Errors encountered:")
        for error in summary['errors']:
            print(f"  - {error}")
    
    print("\n" + "=" * 80)
    print("ONBOARDING COMPLETE!")
    print("=" * 80)
    print(f"\nBrand ID: {brand.brand_id}")
    print(f"Brand Name: {brand.name}")
    
    # Get the created decision space
    from app.decisionspace.models import DecisionSpace
    decision_space = DecisionSpace.objects.filter(brand=brand, is_active=True).first()
    if decision_space:
        print(f"\nDecision Space ID: {decision_space.id}")
        print(f"Decision Space Version: {decision_space.version}")
        print(f"Target Market: {decision_space.target_market}")
        
        # Show summary stats
        from app.decisionspace.models import DecisionStage, DecisionDimension, DecisionPrompt
        stages_count = decision_space.stages.count()
        dimensions_count = DecisionDimension.objects.filter(stage__decision_space=decision_space).count()
        prompts_count = DecisionPrompt.objects.filter(dimension__stage__decision_space=decision_space).count()
        
        print(f"\nSummary:")
        print(f"  Stages: {stages_count}")
        print(f"  Dimensions: {dimensions_count}")
        print(f"  Prompts: {prompts_count}")
        
        from app.decisionspace.models import CompetitorContext
        competitors_count = CompetitorContext.objects.filter(decision_space=decision_space).count()
        print(f"  Competitors: {competitors_count}")
    
    print(f"\nNext Steps:")
    print(f"  1. Review the decision space in admin: http://localhost:8000/admin/")
    print(f"  2. Create a sampling run to execute prompts")
    print(f"  3. Run signal classification after sampling")
    print(f"  4. Compute influence scores")
    print(f"  5. Generate action plans")
    
except Exception as e:
    print(f"\n✗ ERROR during enrichment: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)


