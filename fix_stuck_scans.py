#!/usr/bin/env python3
"""
Script to handle stuck scans in the category intelligence system.
This addresses the database integrity issue found during audit.
"""
import os
import django
from datetime import datetime, timezone, timedelta

# Set up Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.category.models import CategoryScan

def fix_stuck_scans(hours_threshold=24):
    """
    Mark scans as failed if they've been stuck in intermediate states for too long.
    
    Args:
        hours_threshold: Number of hours after which a stuck scan is considered failed
    """
    cutoff_time = datetime.now(timezone.utc) - timedelta(hours=hours_threshold)
    
    # Find scans stuck in intermediate states
    stuck_statuses = ['pending', 'running', 'extracting', 'processing']
    stuck_scans = CategoryScan.objects.filter(
        status__in=stuck_statuses,
        created_at__lt=cutoff_time
    )
    
    print(f"Found {stuck_scans.count()} stuck scans older than {hours_threshold} hours")
    
    if stuck_scans.count() == 0:
        print("No stuck scans to fix.")
        return
    
    # Show details before fixing
    for scan in stuck_scans:
        age_hours = (datetime.now(timezone.utc) - scan.created_at).total_seconds() / 3600
        print(f"  {scan.id}: {scan.status} (age: {age_hours:.1f}h)")
    
    # Ask for confirmation
    confirm = input(f"Mark these {stuck_scans.count()} scans as failed? (y/N): ")
    if confirm.lower() != 'y':
        print("Aborted.")
        return
    
    # Update the scans
    updated = stuck_scans.update(
        status='failed',
        error_message='Marked as failed due to being stuck in intermediate state for too long'
    )
    
    print(f"Successfully marked {updated} scans as failed.")
    print("These scans can now be re-run if needed.")

if __name__ == '__main__':
    print("🔧 Category Intelligence - Stuck Scan Fixer")
    print("=" * 50)
    fix_stuck_scans()