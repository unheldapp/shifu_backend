#!/usr/bin/env python
"""
Script to update Janitri brand data and create separate B2B/B2C decision spaces
with AI-generated stages.
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionStage, DecisionDimension, DecisionPrompt
from app.decisionspace.services import OpenAIService
from decimal import Decimal

print("=" * 80)
print("UPDATING JANITRI FOR B2B/B2C SUPPORT")
print("=" * 80)

# Step 1: Update Brand
print("\n1. Updating Janitri brand...")
try:
    brand = Brand.objects.get(brand_id='janitri')
    brand.target_markets = ['B2B', 'B2C']
    brand.specific_category = 'maternal healthcare'
    brand.save()
    print(f"   ✅ Updated brand: target_markets={brand.target_markets}, specific_category={brand.specific_category}")
except Brand.DoesNotExist:
    print("   ❌ Brand 'janitri' not found")
    exit(1)

# Step 2: Get or create decision spaces for B2B and B2C
print("\n2. Creating/updating decision spaces for B2B and B2C...")

ai_service = OpenAIService()

for target_market in ['B2B', 'B2C']:
    print(f"\n   📋 Processing {target_market} decision space...")
    
    # Get or create decision space
    decision_space, created = DecisionSpace.objects.get_or_create(
        brand=brand,
        target_market=target_market,
        defaults={
            'vertical': 'healthcare',
            'specific_category': brand.specific_category,
            'is_active': True,
            'version': 1
        }
    )
    
    if created:
        print(f"      ✅ Created new {target_market} decision space")
    else:
        print(f"      ℹ️  Using existing {target_market} decision space (ID: {decision_space.id})")
        # Update if needed
        if not decision_space.specific_category:
            decision_space.specific_category = brand.specific_category
            decision_space.save()
    
    # Check if stages already exist
    if decision_space.stages.exists():
        print(f"      ℹ️  Decision space already has {decision_space.stages.count()} stages")
        response = input(f"      Do you want to regenerate stages? (y/n): ").strip().lower()
        if response != 'y':
            print(f"      ⏭️  Skipping stage generation for {target_market}")
            continue
        # Delete existing stages
        decision_space.stages.all().delete()
        print(f"      🗑️  Deleted existing stages")
    
    # Generate stages using AI
    print(f"      🤖 Generating stages using AI...")
    try:
        stages_data = ai_service.generate_decision_stages(
            brand_name=brand.name,
            brand_description=brand.description,
            target_market=target_market,
            specific_category=brand.specific_category,
            industry=brand.industry,
            website=brand.website
        )
        
        if not stages_data:
            print(f"      ⚠️  No stages generated, using fallback")
            # Create default stages
            stages_data = [
                {
                    'name': 'Awareness',
                    'order': 1,
                    'description': 'Initial awareness and discovery stage',
                    'dimensions': [
                        {'name': 'Product Discovery', 'weight': 0.25, 'description': 'How buyers discover products'},
                        {'name': 'Need Identification', 'weight': 0.25, 'description': 'Identifying buyer needs'},
                    ]
                },
                {
                    'name': 'Consideration',
                    'order': 2,
                    'description': 'Evaluating options and features',
                    'dimensions': [
                        {'name': 'Product Features', 'weight': 0.30, 'description': 'Key product features'},
                        {'name': 'Price & Value', 'weight': 0.20, 'description': 'Pricing and value proposition'},
                    ]
                },
            ]
        
        # Create stages and dimensions
        stages_created = 0
        dimensions_created = 0
        
        for stage_data in stages_data:
            stage = DecisionStage.objects.create(
                decision_space=decision_space,
                name=stage_data['name'],
                order=stage_data['order'],
                description=stage_data.get('description', '')
            )
            stages_created += 1
            print(f"         ✓ Created stage: {stage.name}")
            
            for dim_data in stage_data.get('dimensions', []):
                dimension = DecisionDimension.objects.create(
                    stage=stage,
                    name=dim_data['name'],
                    weight=dim_data.get('weight', 0.25),
                    description=dim_data.get('description', '')
                )
                dimensions_created += 1
        
        print(f"      ✅ Created {stages_created} stages and {dimensions_created} dimensions")
        
    except Exception as e:
        print(f"      ❌ Error generating stages: {e}")
        import traceback
        traceback.print_exc()

print("\n" + "=" * 80)
print("SUMMARY")
print("=" * 80)
print(f"✅ Brand updated: target_markets={brand.target_markets}, specific_category={brand.specific_category}")

for target_market in ['B2B', 'B2C']:
    try:
        ds = DecisionSpace.objects.get(brand=brand, target_market=target_market)
        stage_count = ds.stages.count()
        dimension_count = DecisionDimension.objects.filter(stage__decision_space=ds).count()
        prompt_count = DecisionPrompt.objects.filter(dimension__stage__decision_space=ds).count()
        print(f"✅ {target_market} Decision Space: {stage_count} stages, {dimension_count} dimensions, {prompt_count} prompts")
    except DecisionSpace.DoesNotExist:
        print(f"⚠️  {target_market} Decision Space: Not found")

print("\n" + "=" * 80)
print("✅ Update complete!")
print("=" * 80)
print("\nNext steps:")
print("1. Review the generated stages in Django admin")
print("2. Generate prompts for each dimension using the API or regenerate script")
print("3. Run sampling jobs for each decision space")


