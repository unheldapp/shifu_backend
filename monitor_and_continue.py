#!/usr/bin/env python
"""
Monitor pipeline progress and auto-continue once sampling completes
"""
import os
import sys
import time
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.sampling.models import SamplingRun
from app.framing.services import FramingDetectionService
from app.influence.services import InfluenceModelingService
from app.action.services import ActionEngineService

brand = Brand.objects.get(brand_id='janitri')
run = SamplingRun.objects.filter(
    decision_space__brand=brand
).order_by('-created_at').first()

if not run:
    print("No run found")
    sys.exit(1)

print("=" * 80)
print("MONITORING PIPELINE - Auto-continuing when ready")
print("=" * 80)
print(f"\nRun ID: {run.id}")
print(f"Initial Status: {run.status}")
print(f"Initial Progress: {run.completed_prompts}/{run.total_prompts}")

# Monitor until sampling completes
max_wait = 600  # 10 minutes max
check_interval = 30  # Check every 30 seconds
elapsed = 0

while run.status == 'running' and elapsed < max_wait:
    time.sleep(check_interval)
    elapsed += check_interval
    run.refresh_from_db()
    
    print(f"\n[{elapsed//60}m {elapsed%60}s] Status: {run.status} | Progress: {run.completed_prompts}/{run.total_prompts}")
    
    if run.status in ['completed', 'partial']:
        break

if run.status not in ['completed', 'partial']:
    print(f"\n⚠ Run still in '{run.status}' status after {elapsed//60} minutes")
    print("You may need to check manually or mark stuck executions as failed")
    sys.exit(1)

print(f"\n✅ Sampling completed! Continuing with remaining steps...")
print(f"   Final: {run.completed_prompts}/{run.total_prompts} ({run.success_rate:.1f}%)")

# Continue with framing
print("\n" + "─" * 60)
print("Step 3: Framing Detection")
print("─" * 60)

from app.framing.models import DecisionSignal
if not DecisionSignal.objects.filter(sampling_run=run, brand=brand).exists():
    framing_service = FramingDetectionService()
    stats = framing_service.classify_sampling_run(run, brand, verbose=True)
    print(f"✓ Framing: {stats['classified']} signals")
else:
    count = DecisionSignal.objects.filter(sampling_run=run, brand=brand).count()
    print(f"✓ Framing already done: {count} signals")

# Continue with influence
print("\n" + "─" * 60)
print("Step 4: Influence Scoring")
print("─" * 60)

from app.influence.models import InfluenceScore
if not InfluenceScore.objects.filter(sampling_run=run, brand=brand).exists():
    influence_service = InfluenceModelingService()
    summary = influence_service.compute_influence(run, brand, verbose=True)
    print(f"✓ Influence: {summary.get('overall_normalized', 0):.1f}/100")
else:
    overall = InfluenceScore.objects.filter(sampling_run=run, brand=brand, level='overall').first()
    print(f"✓ Influence already computed: {overall.normalized_score}/100")

# Continue with action plan
print("\n" + "─" * 60)
print("Step 5: Action Plan Generation")
print("─" * 60)

from app.action.models import ActionPlan
if not ActionPlan.objects.filter(sampling_run=run, brand=brand).exists():
    action_service = ActionEngineService()
    summary = action_service.generate_action_plan(run, brand, verbose=True)
    print(f"✓ Action Plan: {summary.get('total_actions', 0)} actions")
else:
    plan = ActionPlan.objects.filter(sampling_run=run, brand=brand).first()
    print(f"✓ Action Plan already exists: {plan.id}")

# Final
print("\n" + "=" * 80)
print("✅ FULL PIPELINE COMPLETE!")
print("=" * 80)
print(f"\nDashboard URL:")
print(f"  http://localhost:8000/api/action/dashboard/{brand.brand_id}/{run.decision_space.id}/{run.id}/")


