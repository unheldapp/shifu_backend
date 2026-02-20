"""
Show all dimensions created for Janitri B2C
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionDimension, DecisionStage, DecisionPrompt

brand = Brand.objects.filter(brand_id='janitri').first()
if not brand:
    print("Brand not found")
    exit(0)

space = DecisionSpace.objects.filter(brand=brand, is_active=True).first()
if not space:
    print("Decision space not found")
    exit(0)

print("=" * 80)
print("DECISION SPACE DIMENSIONS - JANITRI B2C")
print("=" * 80)
print(f"\nDecision Space: {space.id} (v{space.version})")
print(f"Target Market: {space.target_market}")
print(f"Category: {space.specific_category}")

total_dimensions = 0
total_prompts = 0

for stage in space.stages.all().order_by('order'):
    print(f"\n{'='*80}")
    print(f"STAGE {stage.order}: {stage.name.upper()}")
    print(f"{'='*80}")
    print(f"Description: {stage.description or 'N/A'}")
    print(f"\nDimensions ({stage.dimensions.count()}):")
    
    for dim in stage.dimensions.all().order_by('name'):
        total_dimensions += 1
        prompts_count = DecisionPrompt.objects.filter(dimension=dim).count()
        total_prompts += prompts_count
        
        status_icon = "✓" if prompts_count > 0 else "⏳"
        print(f"\n  {status_icon} {dim.name}")
        print(f"     Weight: {dim.weight}")
        print(f"     Description: {dim.description or 'N/A'}")
        print(f"     Prompts: {prompts_count}")
        
        if prompts_count > 0:
            # Show prompt type breakdown
            from django.db.models import Count
            prompt_types = DecisionPrompt.objects.filter(dimension=dim).values('prompt_type').annotate(count=Count('id'))
            type_str = ", ".join([f"{pt['prompt_type']}: {pt['count']}" for pt in prompt_types])
            print(f"     Types: {type_str}")
            
            # Show prompt roles breakdown
            prompt_roles = DecisionPrompt.objects.filter(dimension=dim).values('prompt_set_role').annotate(count=Count('id'))
            role_str = ", ".join([f"{pr['prompt_set_role']}: {pr['count']}" for pr in prompt_roles])
            print(f"     Roles: {role_str}")

print("\n" + "=" * 80)
print("SUMMARY")
print("=" * 80)
print(f"Total Stages: {space.stages.count()}")
print(f"Total Dimensions: {total_dimensions}")
print(f"Total Prompts: {total_prompts}")
print("=" * 80)


