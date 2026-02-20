#!/usr/bin/env python
"""
Script to resume a stuck sampling run.
Usage: python resume_stuck_run.py <run_id>
"""
import os
import sys
import django

# Setup Django
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.sampling.models import SamplingRun
from app.sampling.services import SamplingService
from django.utils import timezone
import logging

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def resume_run(run_id=None):
    """Resume a stuck sampling run."""
    if run_id:
        try:
            run = SamplingRun.objects.get(id=run_id)
        except SamplingRun.DoesNotExist:
            print(f"Run {run_id} not found")
            return
    else:
        # Find the latest running run
        runs = SamplingRun.objects.filter(status='running').order_by('-started_at')
        if not runs.exists():
            print("No runs in 'running' status")
            return
        run = runs[0]
    
    print(f"\n=== Resuming Run {run.id} ===")
    print(f"Status: {run.status}")
    print(f"Total prompts: {run.total_prompts}")
    print(f"Completed: {run.completed_prompts}")
    print(f"Failed: {run.failed_prompts}")
    
    # Check execution statuses
    from django.db.models import Count
    execs = run.executions.all()
    status_counts = execs.values('status').annotate(count=Count('id'))
    print(f"\nExecution Status Breakdown:")
    for s in status_counts:
        print(f"  {s['status']}: {s['count']}")
    
    # Check if any are stuck in 'running' for too long
    running_execs = execs.filter(status='running')
    if running_execs.exists():
        oldest_running = running_execs.order_by('started_at').first()
        if oldest_running.started_at:
            age = (timezone.now() - oldest_running.started_at).total_seconds()
            print(f"\n⚠️  {running_execs.count()} executions stuck in 'running' status")
            print(f"   Oldest: {age:.0f} seconds old")
    
    pending = execs.filter(status__in=['pending', 'running']).count()
    print(f"\n📊 {pending} executions need processing")
    
    if pending == 0:
        print("✅ All executions are complete. Marking run as completed.")
        run.mark_completed()
        return
    
    print(f"\n🚀 Resuming execution...")
    try:
        service = SamplingService()
        run = service.execute_sampling_run(run)
        print(f"✅ Run resumed! Status: {run.status}")
        print(f"   Completed: {run.completed_prompts}/{run.total_prompts}")
    except Exception as e:
        print(f"❌ Error resuming run: {e}")
        import traceback
        traceback.print_exc()

if __name__ == '__main__':
    run_id = sys.argv[1] if len(sys.argv) > 1 else None
    resume_run(run_id)


