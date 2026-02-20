"""
Check onboarding status - see what was created
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionPrompt, DecisionDimension, DecisionStage, CompetitorContext

print("=" * 80)
print("ONBOARDING STATUS CHECK")
print("=" * 80)

brand = Brand.objects.filter(brand_id='janitri').first()

if not brand:
    print("\n✗ Brand 'janitri' not found in database")
    print("  Onboarding may not have started or completed.")
    exit(0)

print(f"\n✓ Brand Found: {brand.name}")
print(f"  Brand ID: {brand.brand_id}")
print(f"  Enrichment Status: {brand.enrichment_status}")
print(f"  Industry: {brand.industry}")
print(f"  Category: {brand.specific_category}")
print(f"  Target Markets: {brand.target_markets}")

space = DecisionSpace.objects.filter(brand=brand, is_active=True).first()

if not space:
    print("\n✗ No active Decision Space found")
    print("  Onboarding may still be in progress or failed at decision space creation.")
    exit(0)

print(f"\n✓ Decision Space Found")
print(f"  Space ID: {space.id}")
print(f"  Version: {space.version}")
print(f"  Target Market: {space.target_market}")

stages_count = space.stages.count()
dims_count = DecisionDimension.objects.filter(stage__decision_space=space).count()
prompts_count = DecisionPrompt.objects.filter(dimension__stage__decision_space=space).count()
comps_count = CompetitorContext.objects.filter(decision_space=space).count()

print(f"\n📊 Summary:")
print(f"  Stages: {stages_count}")
print(f"  Dimensions: {dims_count}")
print(f"  Prompts: {prompts_count}")
print(f"  Competitors: {comps_count}")

if stages_count > 0:
    print(f"\n📋 Breakdown by Stage:")
    for stage in space.stages.all().order_by('order'):
        stage_dims = stage.dimensions.count()
        stage_prompts = DecisionPrompt.objects.filter(dimension__stage=stage).count()
        print(f"  {stage.order}. {stage.name}:")
        print(f"     - Dimensions: {stage_dims}")
        print(f"     - Prompts: {stage_prompts}")
        
        if stage_dims > 0:
            print(f"     - Dimension Details:")
            for dim in stage.dimensions.all():
                dim_prompts = DecisionPrompt.objects.filter(dimension=dim).count()
                print(f"       • {dim.name}: {dim_prompts} prompts")

if comps_count > 0:
    print(f"\n🏢 Competitors Found:")
    for comp in CompetitorContext.objects.filter(decision_space=space).order_by('name')[:10]:
        print(f"  - {comp.name} ({comp.competitor_type})")
    if comps_count > 10:
        print(f"  ... and {comps_count - 10} more")

print("\n" + "=" * 80)
if brand.enrichment_status == 'completed':
    print("✓ ONBOARDING COMPLETE!")
elif brand.enrichment_status == 'running':
    print("⏳ ONBOARDING STILL IN PROGRESS...")
elif brand.enrichment_status == 'failed':
    print("✗ ONBOARDING FAILED")
else:
    print(f"⚠ ONBOARDING STATUS: {brand.enrichment_status}")
print("=" * 80)


