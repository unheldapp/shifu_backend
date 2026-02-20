"""
Script to generate action plan for Janitri brand.
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.sampling.models import SamplingRun
from app.action.services import ActionEngineService

print("=" * 80)
print("GENERATING ACTION PLAN FOR JANITRI")
print("=" * 80)

# Get Brand
try:
    brand = Brand.objects.get(brand_id='janitri')
    print(f"\n✓ Brand: {brand.name}")
except Brand.DoesNotExist:
    print("\n✗ Brand 'janitri' not found")
    exit(1)

# Get latest completed sampling run
sampling_run = SamplingRun.objects.filter(
    decision_space__brand=brand,
    status__in=['completed', 'partial']
).order_by('-created_at').first()

if not sampling_run:
    print("\n✗ No completed sampling runs found for Janitri")
    exit(1)

print(f"\n✓ Sampling Run: {sampling_run.id}")
print(f"  Status: {sampling_run.status}")
print(f"  Created: {sampling_run.created_at}")
print(f"  Completed Prompts: {sampling_run.completed_prompts}/{sampling_run.total_prompts}")

# Check if influence scores exist
from app.influence.models import InfluenceScore
has_influence = InfluenceScore.objects.filter(
    sampling_run=sampling_run, brand=brand
).exists()

if not has_influence:
    print("\n⚠  No influence scores found. Computing influence first...")
    from app.influence.services import InfluenceModelingService
    influence_service = InfluenceModelingService()
    influence_summary = influence_service.compute_influence(sampling_run, brand, verbose=True)
    print(f"\n✓ Influence computation complete: {influence_summary.get('overall_normalized', 0):.1f}/100")
else:
    overall = InfluenceScore.objects.filter(
        sampling_run=sampling_run, brand=brand, level='overall'
    ).first()
    if overall:
        print(f"\n✓ Influence scores exist: {overall.normalized_score}/100")

# Generate action plan
print("\n" + "=" * 80)
print("GENERATING ACTION PLAN...")
print("=" * 80)

try:
    service = ActionEngineService()
    summary = service.generate_action_plan(sampling_run, brand, verbose=True)
    
    print("\n" + "=" * 80)
    print("ACTION PLAN GENERATION COMPLETE!")
    print("=" * 80)
    print(f"\nSummary:")
    print(f"  Status: {summary.get('status')}")
    print(f"  Plan ID: {summary.get('plan_id')}")
    print(f"  Total Actions: {summary.get('total_actions', 0)}")
    print(f"    Critical: {summary.get('critical_count', 0)}")
    print(f"    High: {summary.get('high_count', 0)}")
    print(f"    Medium: {summary.get('medium_count', 0)}")
    print(f"    Low: {summary.get('low_count', 0)}")
    print(f"  Brand Influence Score: {summary.get('brand_influence_score', 0):.1f}/100")
    print(f"  Generation Cost: ${summary.get('generation_cost_usd', 0):.4f}")
    
    print(f"\n✓ Action plan generated successfully!")
    print(f"\nView the dashboard at:")
    print(f"  http://localhost:8000/api/action/dashboard/{brand.brand_id}/{sampling_run.decision_space.id}/{sampling_run.id}/")
    
except Exception as e:
    print(f"\n✗ Error generating action plan: {e}")
    import traceback
    traceback.print_exc()
    exit(1)


