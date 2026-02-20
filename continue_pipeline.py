#!/usr/bin/env python
"""
Continue pipeline execution from current state
"""
import os
import sys
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.sampling.models import SamplingRun
from app.sampling.services import SamplingService
from app.framing.services import FramingDetectionService
from app.influence.services import InfluenceModelingService
from app.action.services import ActionEngineService

print("=" * 80)
print("CONTINUE PIPELINE EXECUTION")
print("=" * 80)

brand = Brand.objects.get(brand_id='janitri')
latest_run = SamplingRun.objects.filter(
    decision_space__brand=brand
).order_by('-created_at').first()

if not latest_run:
    print("No sampling run found")
    sys.exit(1)

print(f"\nRun ID: {latest_run.id}")
print(f"Current Status: {latest_run.status}")
print(f"Progress: {latest_run.completed_prompts}/{latest_run.total_prompts}")

# Step 1: Complete sampling if needed
if latest_run.status == 'running':
    print("\n" + "─" * 60)
    print("Completing Sampling Run...")
    print("─" * 60)
    
    sampling_service = SamplingService()
    try:
        latest_run = sampling_service.execute_sampling_run(latest_run)
        print(f"✓ Sampling completed: {latest_run.status}")
        print(f"  Completed: {latest_run.completed_prompts}/{latest_run.total_prompts}")
        print(f"  Failed: {latest_run.failed_prompts}")
        print(f"  Cost: ${latest_run.estimated_cost:.4f}")
    except Exception as e:
        print(f"⚠ Error: {e}")
        import traceback
        traceback.print_exc()

# Step 2: Framing Detection
if latest_run.status in ['completed', 'partial']:
    from app.framing.models import DecisionSignal
    signals_exist = DecisionSignal.objects.filter(
        sampling_run=latest_run, brand=brand
    ).exists()
    
    if not signals_exist:
        print("\n" + "─" * 60)
        print("Running Framing Detection...")
        print("─" * 60)
        
        framing_service = FramingDetectionService()
        try:
            stats = framing_service.classify_sampling_run(
                sampling_run=latest_run,
                brand=brand,
                verbose=True
            )
            print(f"✓ Framing completed: {stats['classified']} signals")
        except Exception as e:
            print(f"⚠ Error: {e}")
            import traceback
            traceback.print_exc()
    else:
        signal_count = DecisionSignal.objects.filter(
            sampling_run=latest_run, brand=brand
        ).count()
        print(f"\n✓ Framing already done: {signal_count} signals")

# Step 3: Influence Scoring
if latest_run.status in ['completed', 'partial']:
    from app.influence.models import InfluenceScore
    scores_exist = InfluenceScore.objects.filter(
        sampling_run=latest_run, brand=brand
    ).exists()
    
    if not scores_exist:
        print("\n" + "─" * 60)
        print("Computing Influence Scores...")
        print("─" * 60)
        
        influence_service = InfluenceModelingService()
        try:
            summary = influence_service.compute_influence(
                sampling_run=latest_run,
                brand=brand,
                verbose=True
            )
            print(f"✓ Influence computed: {summary.get('overall_normalized', 0):.1f}/100")
        except Exception as e:
            print(f"⚠ Error: {e}")
            import traceback
            traceback.print_exc()
    else:
        overall = InfluenceScore.objects.filter(
            sampling_run=latest_run, brand=brand, level='overall'
        ).first()
        if overall:
            print(f"\n✓ Influence already computed: {overall.normalized_score}/100")

# Step 4: Action Plan
if latest_run.status in ['completed', 'partial']:
    from app.action.models import ActionPlan
    plan_exists = ActionPlan.objects.filter(
        sampling_run=latest_run, brand=brand
    ).exists()
    
    if not plan_exists:
        print("\n" + "─" * 60)
        print("Generating Action Plan...")
        print("─" * 60)
        
        action_service = ActionEngineService()
        try:
            summary = action_service.generate_action_plan(
                sampling_run=latest_run,
                brand=brand,
                verbose=True
            )
            print(f"✓ Action plan generated: {summary.get('total_actions', 0)} actions")
        except Exception as e:
            print(f"⚠ Error: {e}")
            import traceback
            traceback.print_exc()
    else:
        plan = ActionPlan.objects.filter(
            sampling_run=latest_run, brand=brand
        ).first()
        if plan:
            print(f"\n✓ Action plan already exists: {plan.id}")

# Final summary
print("\n" + "=" * 80)
print("✅ PIPELINE STATUS")
print("=" * 80)

decision_space = latest_run.decision_space
print(f"\nDashboard URL:")
print(f"  http://localhost:8000/api/action/dashboard/{brand.brand_id}/{decision_space.id}/{latest_run.id}/")


