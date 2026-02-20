"""
Monitor onboarding progress until completion
"""
import os
import django
import time
from datetime import datetime

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionPrompt, DecisionDimension

def check_status():
    brand = Brand.objects.filter(brand_id='janitri').first()
    if not brand:
        return None, None, None, None
    
    space = DecisionSpace.objects.filter(brand=brand, is_active=True).first()
    if not space:
        return brand, None, None, None
    
    total_prompts = DecisionPrompt.objects.filter(dimension__stage__decision_space=space).count()
    
    # Calculate expected (20 dimensions * ~13-14 prompts each = ~276)
    total_expected = 276
    
    return brand, space, total_prompts, total_expected

print("=" * 80)
print("MONITORING ONBOARDING PROGRESS")
print("=" * 80)
print("\nChecking every 30 seconds...")
print("Press Ctrl+C to stop monitoring\n")

last_prompt_count = 0
check_count = 0

try:
    while True:
        check_count += 1
        brand, space, current_prompts, expected = check_status()
        
        if not brand:
            print(f"[{datetime.now().strftime('%H:%M:%S')}] Brand not found. Waiting...")
            time.sleep(30)
            continue
        
        status = brand.enrichment_status
        timestamp = datetime.now().strftime('%H:%M:%S')
        
        if current_prompts is not None:
            progress_pct = int((current_prompts / expected) * 100) if expected > 0 else 0
            remaining = expected - current_prompts
            
            # Show progress
            if current_prompts != last_prompt_count:
                print(f"[{timestamp}] Check #{check_count}")
                print(f"  Status: {status}")
                print(f"  Prompts: {current_prompts}/{expected} ({progress_pct}%)")
                print(f"  Remaining: {remaining} prompts")
                
                if current_prompts > last_prompt_count:
                    new_prompts = current_prompts - last_prompt_count
                    print(f"  ⚡ Generated {new_prompts} new prompts since last check")
                
                last_prompt_count = current_prompts
            else:
                print(f"[{timestamp}] No change - still at {current_prompts} prompts")
            
            # Check if completed
            if status == 'completed':
                print("\n" + "=" * 80)
                print("✓ ONBOARDING COMPLETED!")
                print("=" * 80)
                print(f"Final count: {current_prompts} prompts")
                break
            elif status == 'failed':
                print("\n" + "=" * 80)
                print("✗ ONBOARDING FAILED!")
                print("=" * 80)
                break
        else:
            print(f"[{timestamp}] Status: {status} (waiting for decision space...)")
        
        time.sleep(30)  # Check every 30 seconds

except KeyboardInterrupt:
    print("\n\nMonitoring stopped by user")
    if brand and current_prompts is not None:
        print(f"\nFinal status: {brand.enrichment_status}")
        print(f"Final prompt count: {current_prompts}/{expected}")


