#!/usr/bin/env python
"""
Script to clean up existing prompts for Janitri decision spaces.
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionPrompt

print("=" * 80)
print("CLEANING UP JANITRI PROMPTS")
print("=" * 80)

try:
    brand = Brand.objects.get(brand_id='janitri')
    print(f"\n✓ Found brand: {brand.name}")
    
    # Get all decision spaces for Janitri
    decision_spaces = DecisionSpace.objects.filter(brand=brand)
    print(f"✓ Found {decision_spaces.count()} decision space(s)")
    
    total_deleted = 0
    for decision_space in decision_spaces:
        prompts_count = DecisionPrompt.objects.filter(
            dimension__stage__decision_space=decision_space
        ).count()
        
        if prompts_count > 0:
            print(f"\n  Deleting {prompts_count} prompts from {decision_space.target_market} decision space...")
            deleted = DecisionPrompt.objects.filter(
                dimension__stage__decision_space=decision_space
            ).delete()[0]
            total_deleted += deleted
            print(f"  ✓ Deleted {deleted} prompts")
        else:
            print(f"\n  No prompts found for {decision_space.target_market} decision space")
    
    print("\n" + "=" * 80)
    print(f"✓ Total prompts deleted: {total_deleted}")
    print("=" * 80)
    
except Brand.DoesNotExist:
    print("\n✗ Error: Janitri brand not found")
except Exception as e:
    print(f"\n✗ Error: {e}")
    import traceback
    traceback.print_exc()


