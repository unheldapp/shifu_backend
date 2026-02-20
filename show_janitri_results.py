"""
Comprehensive results view for Janitri onboarding.
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionStage, DecisionDimension, DecisionPrompt
from app.sampling.models import SamplingRun, SamplingPromptExecution
from decimal import Decimal

print("=" * 100)
print("JANITRI ONBOARDING - COMPREHENSIVE RESULTS")
print("=" * 100)

# 1. Brand Information
brand = Brand.objects.get(brand_id='janitri')
print(f"\n📋 BRAND INFORMATION")
print(f"   Name: {brand.name}")
print(f"   Industry: {brand.industry.title()}")
print(f"   Website: {brand.website}")
print(f"   Region: {brand.region}")
print(f"   Company Size: {brand.company_size}")
print(f"   Status: {brand.onboarding_status}")
print(f"   Description: {brand.description[:100]}...")

# 2. Decision Space Structure
decision_space = DecisionSpace.objects.get(brand=brand, version=1)
print(f"\n📊 DECISION SPACE STRUCTURE")
print(f"   Version: {decision_space.version}")
print(f"   Vertical: {decision_space.vertical}")
print(f"   Active: {decision_space.is_active}")

stages = decision_space.stages.all().order_by('order')
total_dimensions = 0
total_prompts = 0

print(f"\n   Stages & Dimensions:")
for stage in stages:
    dimensions = stage.dimensions.all()
    stage_prompts = sum(dim.prompts.count() for dim in dimensions)
    total_dimensions += dimensions.count()
    total_prompts += stage_prompts
    
    print(f"\n   {stage.order}. {stage.name}")
    print(f"      Description: {stage.description}")
    print(f"      Dimensions: {dimensions.count()}")
    print(f"      Prompts: {stage_prompts}")
    
    for dim in dimensions:
        prompt_count = dim.prompts.count()
        print(f"        - {dim.name} (weight: {dim.weight}) - {prompt_count} prompts")

print(f"\n   TOTAL: {stages.count()} stages, {total_dimensions} dimensions, {total_prompts} prompts")

# 3. Sampling Run Results
print(f"\n🚀 SAMPLING RUN RESULTS")
sampling_runs = SamplingRun.objects.filter(decision_space=decision_space).order_by('-created_at')

for run in sampling_runs[:3]:
    print(f"\n   Run ID: {str(run.id)[:8]}...")
    print(f"   Type: {run.run_type.title()}")
    print(f"   Status: {run.status.upper()}")
    print(f"   Created: {run.created_at.strftime('%Y-%m-%d %H:%M:%S')}")
    
    if run.started_at:
        print(f"   Started: {run.started_at.strftime('%Y-%m-%d %H:%M:%S')}")
    if run.completed_at:
        print(f"   Completed: {run.completed_at.strftime('%Y-%m-%d %H:%M:%S')}")
    
    print(f"\n   Execution Statistics:")
    print(f"      Total Prompts: {run.total_prompts}")
    print(f"      Completed: {run.completed_prompts} ({run.success_rate:.1f}%)")
    print(f"      Failed: {run.failed_prompts}")
    print(f"      Tier A: {run.tier_a_count} ({run.tier_a_count/run.total_prompts*100:.1f}%)")
    print(f"      Tier B: {run.tier_b_count} ({run.tier_b_count/run.total_prompts*100:.1f}%)")
    
    print(f"\n   Cost Analysis:")
    print(f"      Total Tokens: {run.total_tokens:,}")
    print(f"      Estimated Cost: ${run.estimated_cost:.4f}")
    if run.completed_prompts > 0:
        avg_tokens = run.total_tokens / run.completed_prompts
        avg_cost = run.estimated_cost / Decimal(run.completed_prompts)
        print(f"      Avg Tokens/Prompt: {avg_tokens:.0f}")
        print(f"      Avg Cost/Prompt: ${avg_cost:.6f}")

# 4. Sample Responses by Stage
print(f"\n💬 SAMPLE AI RESPONSES BY DECISION STAGE")
print("=" * 100)

latest_run = sampling_runs.first()
if latest_run and latest_run.completed_prompts > 0:
    executions = latest_run.executions.filter(status='completed').select_related(
        'prompt', 'prompt__dimension', 'prompt__dimension__stage'
    )
    
    # Group by stage
    by_stage = {}
    for exec in executions:
        stage_name = exec.prompt.dimension.stage.name
        if stage_name not in by_stage:
            by_stage[stage_name] = []
        by_stage[stage_name].append(exec)
    
    for stage_name in ['Awareness', 'Consideration', 'Comparison', 'Trust / Risk', 'Conversion / Choice']:
        if stage_name in by_stage:
            stage_execs = by_stage[stage_name][:2]  # Show 2 per stage
            print(f"\n📌 {stage_name.upper()}")
            print("-" * 100)
            
            for i, exec in enumerate(stage_execs, 1):
                print(f"\n   Example {i}:")
                print(f"   Prompt: {exec.prompt.text}")
                print(f"   Dimension: {exec.prompt.dimension.name}")
                print(f"   Tier: {exec.tier} | Model: {exec.model}")
                print(f"   Response: {exec.response_text[:300]}...")
                print(f"   Tokens: {exec.tokens_used} | Cost: ${exec.estimated_cost:.6f}")

# 5. Summary Statistics
print(f"\n📈 SUMMARY STATISTICS")
print("=" * 100)

if latest_run and latest_run.completed_prompts > 0:
    all_executions = latest_run.executions.filter(status='completed')
    
    # Tier breakdown
    tier_a_execs = all_executions.filter(tier='A')
    tier_b_execs = all_executions.filter(tier='B')
    
    print(f"\n   Tier Distribution:")
    print(f"      Tier A: {tier_a_execs.count()} executions")
    print(f"      Tier B: {tier_b_execs.count()} executions")
    print(f"      Tier B %: {tier_b_execs.count()/all_executions.count()*100:.1f}% (Target: 15%)")
    
    # Cost breakdown
    tier_a_cost = sum(exec.estimated_cost for exec in tier_a_execs)
    tier_b_cost = sum(exec.estimated_cost for exec in tier_b_execs)
    
    print(f"\n   Cost Breakdown:")
    print(f"      Tier A Total: ${tier_a_cost:.4f}")
    print(f"      Tier B Total: ${tier_b_cost:.4f}")
    print(f"      Total: ${latest_run.estimated_cost:.4f}")
    
    # Response length analysis
    avg_response_length = sum(len(exec.response_text) for exec in all_executions) / all_executions.count()
    print(f"\n   Response Analysis:")
    print(f"      Average Response Length: {avg_response_length:.0f} characters")
    print(f"      Average Tokens: {latest_run.total_tokens/latest_run.completed_prompts:.0f}")

print(f"\n✅ ONBOARDING COMPLETE!")
print("=" * 100)
print(f"\nNext Steps:")
print(f"  1. View in Admin: http://localhost:8000/admin/")
print(f"  2. API Endpoints:")
print(f"     - Brand: http://localhost:8000/api/brand/brands/{brand.id}/")
print(f"     - Decision Space: http://localhost:8000/api/decisionspace/spaces/{decision_space.id}/")
print(f"     - Sampling Run: http://localhost:8000/api/sampling/runs/{latest_run.id}/")
print(f"  3. Export Decision Space: http://localhost:8000/api/decisionspace/spaces/{decision_space.id}/export/")


