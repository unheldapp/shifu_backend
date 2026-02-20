"""
Check if onboarding process is stuck or failed
"""
import os
import django
from datetime import datetime, timedelta

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionPrompt
from django.utils import timezone

brand = Brand.objects.filter(brand_id='janitri').first()
if not brand:
    print("Brand not found")
    exit(0)

space = DecisionSpace.objects.filter(brand=brand, is_active=True).first()
if not space:
    print("Decision space not found")
    exit(0)

print("=" * 80)
print("PROCESS STATUS CHECK")
print("=" * 80)

print(f"\nBrand: {brand.name}")
print(f"Enrichment Status: {brand.enrichment_status}")

# Check when enrichment started
if hasattr(brand, 'enriched_at') and brand.enriched_at:
    print(f"Enrichment Started: {brand.enriched_at}")
    elapsed = timezone.now() - brand.enriched_at
    print(f"Time Elapsed: {elapsed}")
else:
    print("Enrichment Started: Unknown")

# Check last prompt created
last_prompt = DecisionPrompt.objects.filter(
    dimension__stage__decision_space=space
).order_by('-created_at').first()

if last_prompt:
    print(f"\nLast Prompt Created: {last_prompt.created_at}")
    time_since_last = timezone.now() - last_prompt.created_at
    print(f"Time Since Last Prompt: {time_since_last}")
    
    if time_since_last > timedelta(minutes=10):
        print(f"\n⚠️  WARNING: No prompts created in {time_since_last}")
        print("   Process may have stopped or is stuck")
    else:
        print(f"\n✓ Recent activity: Last prompt {time_since_last} ago")
else:
    print("\n⚠️  No prompts found")

# Check total prompts
total_prompts = DecisionPrompt.objects.filter(dimension__stage__decision_space=space).count()
print(f"\nTotal Prompts: {total_prompts}")

# Check for incomplete dimensions
from app.decisionspace.models import DecisionDimension
incomplete = []
for dim in DecisionDimension.objects.filter(stage__decision_space=space):
    count = DecisionPrompt.objects.filter(dimension=dim).count()
    if count == 0:
        incomplete.append(f"{dim.stage.name} > {dim.name}")

if incomplete:
    print(f"\n⚠️  Incomplete Dimensions ({len(incomplete)}):")
    for dim_path in incomplete[:5]:
        print(f"   - {dim_path}")
    if len(incomplete) > 5:
        print(f"   ... and {len(incomplete) - 5} more")

print("\n" + "=" * 80)
if brand.enrichment_status == 'running' and last_prompt and time_since_last > timedelta(minutes=10):
    print("⚠️  STATUS: Process appears to be STUCK or STOPPED")
    print("   Recommendation: Check logs or restart the process")
elif brand.enrichment_status == 'completed':
    print("✓ STATUS: Process COMPLETED")
elif brand.enrichment_status == 'failed':
    print("✗ STATUS: Process FAILED")
else:
    print(f"⏳ STATUS: {brand.enrichment_status.upper()}")
print("=" * 80)


