"""
Check detailed prompt generation progress and estimate remaining
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionPrompt, DecisionDimension, DecisionStage

brand = Brand.objects.filter(brand_id='janitri').first()
if not brand:
    print("Brand not found")
    exit(0)

space = DecisionSpace.objects.filter(brand=brand, is_active=True).first()
if not space:
    print("Decision space not found")
    exit(0)

print("=" * 80)
print("PROMPT GENERATION PROGRESS")
print("=" * 80)
print(f"\nBrand: {brand.name}")
print(f"Enrichment Status: {brand.enrichment_status}")
print(f"Decision Space: {space.id} (v{space.version})")

total_prompts = 0
total_expected = 0
incomplete_dimensions = []

for stage in space.stages.all().order_by('order'):
    print(f"\n{stage.order}. {stage.name}:")
    for dim in stage.dimensions.all().order_by('name'):
        prompts_count = DecisionPrompt.objects.filter(dimension=dim).count()
        total_prompts += prompts_count
        
        # Estimate expected prompts per dimension
        # Based on the pattern: ~13-14 prompts per dimension (canonical + exploratory + stress)
        # But it varies by stage and prompt type mix
        if stage.name.lower() in ['awareness']:
            expected = 13  # generic only
        elif stage.name.lower() in ['consideration']:
            expected = 14  # generic + brand_aware mix
        elif stage.name.lower() in ['comparison']:
            expected = 14  # brand_aware + brand_specific mix
        else:  # trust/risk, conversion
            expected = 14  # brand_aware + brand_specific mix
        
        total_expected += expected
        
        status = "✓" if prompts_count >= expected else "⏳"
        print(f"   {status} {dim.name}: {prompts_count}/{expected} prompts")
        
        if prompts_count < expected:
            incomplete_dimensions.append({
                'stage': stage.name,
                'dimension': dim.name,
                'current': prompts_count,
                'expected': expected,
                'remaining': expected - prompts_count
            })

print("\n" + "=" * 80)
print(f"TOTAL PROGRESS: {total_prompts}/{total_expected} prompts ({int((total_prompts/total_expected)*100) if total_expected > 0 else 0}%)")
print("=" * 80)

if incomplete_dimensions:
    remaining = sum(d['remaining'] for d in incomplete_dimensions)
    print(f"\n⏳ REMAINING: {remaining} prompts")
    print(f"\nIncomplete Dimensions:")
    for dim_info in incomplete_dimensions:
        print(f"  - {dim_info['stage']} > {dim_info['dimension']}: {dim_info['current']}/{dim_info['expected']} ({dim_info['remaining']} remaining)")
else:
    print("\n✓ ALL PROMPTS GENERATED!")

print(f"\nEnrichment Status: {brand.enrichment_status}")
if brand.enrichment_status == 'running':
    print("⏳ Process is still running...")
elif brand.enrichment_status == 'completed':
    print("✓ Process completed!")
elif brand.enrichment_status == 'failed':
    print("✗ Process failed!")


