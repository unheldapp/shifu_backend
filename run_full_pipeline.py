#!/usr/bin/env python
"""
Full Pipeline Execution for Janitri
===================================
Runs all 5 steps:
1. Create sampling run (canonical_only for scoring)
2. Execute sampling run (call OpenAI API)
3. Run framing detection (classify responses)
4. Compute influence scores
5. Generate action plan
"""
import os
import sys
import django
from decimal import Decimal

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace
from app.sampling.services import SamplingService
from app.framing.services import FramingDetectionService
from app.influence.services import InfluenceModelingService
from app.action.services import ActionEngineService

print("=" * 80)
print("FULL PIPELINE EXECUTION — JANITRI")
print("=" * 80)

# ── Step 1: Get Brand & Decision Space ──
try:
    brand = Brand.objects.get(brand_id='janitri')
    print(f"\n✓ Brand: {brand.name}")
except Brand.DoesNotExist:
    print("\n✗ Brand 'janitri' not found")
    sys.exit(1)

decision_space = DecisionSpace.objects.filter(
    brand=brand, is_active=True
).first()

if not decision_space:
    print("\n✗ No active decision space found")
    sys.exit(1)

print(f"✓ Decision Space: {decision_space} (v{decision_space.version})")

# ── Step 2: Create Sampling Run (canonical_only for scoring) ──
print("\n" + "─" * 60)
print("STEP 1: Creating Sampling Run (canonical_only)")
print("─" * 60)

sampling_service = SamplingService()

try:
    sampling_run = sampling_service.create_sampling_run(
        decision_space=decision_space,
        run_type='manual',
        run_scope='canonical_only',  # Only canonical prompts for stable scoring
        metadata={
            'description': 'Full pipeline run with stratified prompts',
            'pipeline_version': 'v3_stratified',
        }
    )
    print(f"✓ Sampling Run created: {sampling_run.id}")
    print(f"  Total prompts: {sampling_run.total_prompts}")
    print(f"  Run scope: {sampling_run.run_scope}")
except Exception as e:
    print(f"✗ Error creating sampling run: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

# ── Step 3: Execute Sampling Run ──
print("\n" + "─" * 60)
print("STEP 2: Executing Sampling Run")
print("─" * 60)
print("  This will call OpenAI API for each prompt...")
print("  This may take several minutes depending on prompt count...")

try:
    sampling_run = sampling_service.execute_sampling_run(sampling_run)
    print(f"✓ Sampling Run completed!")
    print(f"  Status: {sampling_run.status}")
    print(f"  Completed: {sampling_run.completed_prompts}/{sampling_run.total_prompts}")
    print(f"  Failed: {sampling_run.failed_prompts}")
    print(f"  Success Rate: {sampling_run.success_rate:.1f}%")
    print(f"  Total Tokens: {sampling_run.total_tokens:,}")
    print(f"  Estimated Cost: ${sampling_run.estimated_cost:.4f}")
    
    if sampling_run.status not in ['completed', 'partial']:
        print(f"\n⚠  Sampling run did not complete successfully. Status: {sampling_run.status}")
        sys.exit(1)
except Exception as e:
    print(f"✗ Error executing sampling run: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

# ── Step 4: Run Framing Detection ──
print("\n" + "─" * 60)
print("STEP 3: Running Framing Detection")
print("─" * 60)

framing_service = FramingDetectionService()

try:
    stats = framing_service.classify_sampling_run(
        sampling_run=sampling_run,
        brand=brand,
        verbose=True
    )
    print(f"✓ Framing detection completed!")
    print(f"  Total executions: {stats['total']}")
    print(f"  Classified: {stats['total_classified']}")
    print(f"  Failed: {stats['failed']}")
    print(f"  Tier A: {stats['tier_a_count']}")
    print(f"  Tier B: {stats['tier_b_count']}")
except Exception as e:
    print(f"✗ Error during framing detection: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

# ── Step 5: Compute Influence Scores ──
print("\n" + "─" * 60)
print("STEP 4: Computing Influence Scores")
print("─" * 60)

influence_service = InfluenceModelingService()

try:
    influence_summary = influence_service.compute_influence(
        sampling_run=sampling_run,
        brand=brand,
        verbose=True
    )
    print(f"✓ Influence computation completed!")
    print(f"  Overall Score: {influence_summary.get('overall_normalized', 0):.1f}/100")
    print(f"  Canonical signals: {influence_summary.get('canonical_signals', 0)}")
    print(f"  Insight signals: {influence_summary.get('insight_signals', 0)}")
    
    if 'stages' in influence_summary:
        print(f"\n  Stage Scores:")
        for stage_name, stage_data in influence_summary['stages'].items():
            direction = stage_data.get('direction', 'new')
            arrow = {'up': '↑', 'down': '↓', 'stable': '→', 'new': '●'}.get(direction, '?')
            print(f"    {stage_name:30s} {stage_data.get('normalized', 0):5.1f}/100 {arrow}")
except Exception as e:
    print(f"✗ Error computing influence: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

# ── Step 6: Generate Action Plan ──
print("\n" + "─" * 60)
print("STEP 5: Generating Action Plan")
print("─" * 60)

action_service = ActionEngineService()

try:
    action_summary = action_service.generate_action_plan(
        sampling_run=sampling_run,
        brand=brand,
        verbose=True
    )
    print(f"✓ Action plan generated!")
    print(f"  Status: {action_summary.get('status')}")
    print(f"  Plan ID: {action_summary.get('plan_id')}")
    print(f"  Total Actions: {action_summary.get('total_actions', 0)}")
    print(f"    Critical: {action_summary.get('critical_count', 0)}")
    print(f"    High: {action_summary.get('high_count', 0)}")
    print(f"    Medium: {action_summary.get('medium_count', 0)}")
    print(f"    Low: {action_summary.get('low_count', 0)}")
    print(f"  Brand Influence Score: {action_summary.get('brand_influence_score', 0):.1f}/100")
    print(f"  Generation Cost: ${action_summary.get('generation_cost_usd', 0):.4f}")
except Exception as e:
    print(f"✗ Error generating action plan: {e}")
    import traceback
    traceback.print_exc()
    sys.exit(1)

# ── Final Summary ──
print("\n" + "=" * 80)
print("✅ FULL PIPELINE EXECUTION COMPLETE!")
print("=" * 80)

print(f"\n📊 Results Summary:")
print(f"  Sampling Run ID: {sampling_run.id}")
print(f"  Prompts Executed: {sampling_run.completed_prompts}/{sampling_run.total_prompts}")
print(f"  Signals Classified: {stats['total_classified']}")
print(f"  Overall Influence: {influence_summary.get('overall_normalized', 0):.1f}/100")
print(f"  Action Plan: {action_summary.get('total_actions', 0)} actions generated")

print(f"\n🌐 Dashboard URLs:")
print(f"  Action Dashboard:")
print(f"    http://localhost:8000/api/action/dashboard/{brand.brand_id}/{decision_space.id}/{sampling_run.id}/")
print(f"  Influence Scores API:")
print(f"    http://localhost:8000/api/influence/scores/?sampling_run={sampling_run.id}&brand={brand.brand_id}")
print(f"  Decision Signals API:")
print(f"    http://localhost:8000/api/framing/signals/?sampling_run={sampling_run.id}&brand={brand.brand_id}")

print("\n" + "=" * 80)


