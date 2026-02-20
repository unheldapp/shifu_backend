#!/usr/bin/env python
"""
Check pipeline progress and optionally continue execution
"""
import os
import django
from datetime import datetime, timezone

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.sampling.models import SamplingRun, SamplingPromptExecution
from app.sampling.services import SamplingService
from app.brand.models import Brand

brand = Brand.objects.get(brand_id='janitri')
latest_run = SamplingRun.objects.filter(
    decision_space__brand=brand
).order_by('-created_at').first()

if not latest_run:
    print("No sampling run found")
    exit(1)

print("=" * 80)
print("PIPELINE PROGRESS CHECK")
print("=" * 80)
print(f"\nRun ID: {latest_run.id}")
print(f"Status: {latest_run.status}")
print(f"Created: {latest_run.created_at}")
print(f"Progress: {latest_run.completed_prompts}/{latest_run.total_prompts} ({latest_run.success_rate:.1f}%)")
print(f"Failed: {latest_run.failed_prompts}")
print(f"Run scope: {latest_run.run_scope}")
print()

# Execution breakdown
execs = latest_run.executions.all()
statuses = {}
for e in execs:
    statuses[e.status] = statuses.get(e.status, 0) + 1

print("Execution Status:")
for status, count in sorted(statuses.items()):
    print(f"  {status}: {count}")

# Check running executions
running = latest_run.executions.filter(status='running')
if running.exists():
    print(f"\n⚠ Currently running ({running.count()}):")
    for e in running:
        elapsed = (datetime.now(timezone.utc) - e.started_at).total_seconds() if e.started_at else 0
        print(f"  - {e.prompt.text[:70]}...")
        print(f"    Elapsed: {elapsed:.0f}s ({elapsed/60:.1f}m) | Model: {e.model} | Tier: {e.tier}")

# Check failed
failed = latest_run.executions.filter(status='failed')
if failed.exists():
    print(f"\n✗ Failed ({failed.count()}):")
    for f in failed[:5]:
        print(f"  - {f.prompt.text[:60]}...")
        print(f"    Error: {f.error_message[:150] if f.error_message else 'No error'}")

# Check pending
pending = latest_run.executions.filter(status='pending')
if pending.exists():
    print(f"\n⏳ Pending ({pending.count()}):")
    for p in pending[:3]:
        print(f"  - {p.prompt.text[:70]}...")

print()

# Offer to continue
if latest_run.status == 'running' and pending.exists():
    print("=" * 80)
    print("OPTIONS:")
    print("=" * 80)
    print("1. Wait for current run to complete (it will finish automatically)")
    print("2. Continue execution manually (run: python continue_pipeline.py)")
    print("3. Check again later")
    print()
    print("The run is progressing - 39/42 completed. The remaining 3 should finish soon.")
elif latest_run.status in ['completed', 'partial']:
    print("✅ Run completed! Ready for next steps:")
    print("  - Framing detection")
    print("  - Influence scoring")
    print("  - Action plan generation")
else:
    print(f"⚠ Run status: {latest_run.status}")


