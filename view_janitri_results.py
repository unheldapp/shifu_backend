"""
Script to view Janitri onboarding results.
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionStage, DecisionDimension, DecisionPrompt
from app.sampling.models import SamplingRun, SamplingPromptExecution

print("=" * 80)
print("JANITRI ONBOARDING RESULTS")
print("=" * 80)

# Get Brand
try:
    brand = Brand.objects.get(brand_id='janitri')
    print(f"\n✓ Brand: {brand.name}")
    print(f"  Industry: {brand.industry}")
    print(f"  Website: {brand.website}")
    print(f"  Status: {brand.onboarding_status}")
except Brand.DoesNotExist:
    print("\n✗ Brand not found")
    exit(1)

# Get Decision Space
try:
    decision_space = DecisionSpace.objects.get(brand=brand, version=1)
    print(f"\n✓ Decision Space: {decision_space}")
    print(f"  Version: {decision_space.version}")
    print(f"  Active: {decision_space.is_active}")
    
    # Count stages
    stages = decision_space.stages.all()
    print(f"\n  Stages: {stages.count()}")
    for stage in stages:
        dimensions = stage.dimensions.all()
        total_prompts = sum(dim.prompts.count() for dim in dimensions)
        print(f"    - {stage.name}: {dimensions.count()} dimensions, {total_prompts} prompts")
        
except DecisionSpace.DoesNotExist:
    print("\n✗ Decision Space not found")
    exit(1)

# Get Sampling Runs
sampling_runs = SamplingRun.objects.filter(decision_space=decision_space).order_by('-created_at')
print(f"\n✓ Sampling Runs: {sampling_runs.count()}")

for run in sampling_runs[:5]:  # Show last 5 runs
    print(f"\n  Run {run.id}:")
    print(f"    Status: {run.status}")
    print(f"    Type: {run.run_type}")
    print(f"    Total Prompts: {run.total_prompts}")
    print(f"    Completed: {run.completed_prompts}")
    print(f"    Failed: {run.failed_prompts}")
    print(f"    Success Rate: {run.success_rate:.1f}%")
    print(f"    Tokens: {run.total_tokens:,}")
    print(f"    Cost: ${run.estimated_cost:.4f}")
    print(f"    Tier A: {run.tier_a_count}, Tier B: {run.tier_b_count}")
    
    # Show sample executions
    if run.status == 'completed':
        executions = run.executions.filter(status='completed')[:3]
        print(f"\n    Sample Responses:")
        for i, exec in enumerate(executions, 1):
            print(f"      {i}. {exec.prompt.text[:60]}...")
            print(f"         Response: {exec.response_text[:100]}...")
            print(f"         Tier: {exec.tier}, Tokens: {exec.tokens_used}, Cost: ${exec.estimated_cost:.6f}")

print("\n" + "=" * 80)


