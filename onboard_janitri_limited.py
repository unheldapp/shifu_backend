#!/usr/bin/env python
"""
Onboard Janitri with limited prompts (20-30 total) for testing.
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.contrib.auth.models import User
from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionStage, DecisionDimension, DecisionPrompt
from app.sampling.models import SamplingRun
from app.sampling.services import SamplingService
from app.decisionspace.services import OpenAIService
from app.framing.services import FramingDetectionService
from decimal import Decimal

# Create or get admin user
admin_user, _ = User.objects.get_or_create(
    username='admin',
    defaults={'email': 'admin@example.com', 'is_staff': True, 'is_superuser': True}
)

print("=" * 80)
print("ONBOARDING JANITRI (LIMITED - 20-30 PROMPTS)")
print("=" * 80)

# Step 1: Get Brand
print("\n1. Getting Brand: Janitri")
try:
    brand = Brand.objects.get(brand_id='janitri')
    print(f"✓ Brand found: {brand.name}")
except Brand.DoesNotExist:
    print("Error: Janitri brand not found. Please create it first.")
    exit(1)

ai_service = OpenAIService()
sampling_service = SamplingService()
framing_service = FramingDetectionService()

# Step 2: Create Decision Space for B2C
print("\n2. Creating Decision Space for B2C")
decision_space, created = DecisionSpace.objects.get_or_create(
    brand=brand,
    target_market='B2C',
    version=1,
    defaults={
        'vertical': brand.industry,
        'specific_category': brand.specific_category,
        'is_active': True,
        'created_by': admin_user,
        'metadata': {'description': 'Decision space for Janitri B2C market - limited test'}
    }
)
if created:
    print(f"✓ Decision Space created: {decision_space.id}")
else:
    print(f"✓ Decision Space already exists: {decision_space.id}")
    # Delete existing stages/dimensions/prompts if they exist
    DecisionStage.objects.filter(decision_space=decision_space).delete()
    print("  ✓ Cleaned up existing stages/dimensions/prompts")

# Step 3: Generate Stages using AI
print("\n3. Generating Decision Stages using AI")
stages_data = None
try:
    stages_data = ai_service.generate_decision_stages(
        brand_name=brand.name,
        brand_description=brand.description,
        target_market='B2C',
        specific_category=brand.specific_category,
        industry=brand.industry,
        website=brand.website
    )
    if not stages_data or len(stages_data) == 0:
        raise ValueError("Empty stages data returned")
except Exception as e:
    print(f"  ⚠ Error generating stages: {e}")
    print("  Using fallback default stages...")
    # Create default stages as fallback
    stages_data = [
        {
            'name': 'Awareness',
            'order': 1,
            'description': 'Initial awareness and discovery stage',
            'dimensions': [
                {'name': 'Product Discovery', 'weight': 0.5, 'description': 'How buyers discover products'},
                {'name': 'Need Identification', 'weight': 0.5, 'description': 'Understanding buyer needs'},
            ]
        },
        {
            'name': 'Consideration',
            'order': 2,
            'description': 'Evaluating different options and features',
            'dimensions': [
                {'name': 'Feature Comparison', 'weight': 0.5, 'description': 'Comparing product features'},
                {'name': 'Pricing & Value', 'weight': 0.5, 'description': 'Evaluating cost and benefits'},
            ]
        },
        {
            'name': 'Trust / Risk',
            'order': 3,
            'description': 'Assessing safety, reliability, and credibility',
            'dimensions': [
                {'name': 'Safety & Privacy', 'weight': 0.5, 'description': 'Data security and privacy concerns'},
                {'name': 'Reliability & Accuracy', 'weight': 0.5, 'description': 'Product reliability and accuracy'},
            ]
        },
        {
            'name': 'Conversion / Choice',
            'order': 4,
            'description': 'Final decision to purchase',
            'dimensions': [
                {'name': 'Purchase Decision', 'weight': 1.0, 'description': 'Factors influencing the final purchase'},
            ]
        },
    ]

for stage_data in stages_data:
    stage = DecisionStage.objects.create(
        decision_space=decision_space,
        name=stage_data['name'],
        order=stage_data['order'],
        description=stage_data.get('description', '')
    )
    print(f"  ✓ Stage created: {stage.name}")
    
    for dim_data in stage_data['dimensions']:
        DecisionDimension.objects.create(
            stage=stage,
            name=dim_data['name'],
            weight=Decimal(str(dim_data['weight'])),
            description=dim_data.get('description', '')
        )
        print(f"    ✓ Dimension: {dim_data['name']}")

# Step 4: Generate Limited Prompts (20-30 total)
print("\n4. Generating Limited Prompts (20-30 total)")
dimensions = DecisionDimension.objects.filter(stage__decision_space=decision_space).order_by('stage__order', 'name')
total_dimensions = dimensions.count()

# Calculate prompts per dimension to get ~25 total
target_total = 25
prompts_per_dimension = max(1, target_total // total_dimensions)
remaining_prompts = target_total - (prompts_per_dimension * total_dimensions)

print(f"  Total dimensions: {total_dimensions}")
print(f"  Prompts per dimension: {prompts_per_dimension}")
print(f"  Remaining to distribute: {remaining_prompts}")

prompts_created = 0
for i, dimension in enumerate(dimensions):
    # Add extra prompts to first few dimensions if needed
    count = prompts_per_dimension + (1 if i < remaining_prompts else 0)
    
    stage_name = dimension.stage.name.lower()
    
    # Determine prompt type distribution based on stage
    if stage_name in ['awareness']:
        prompt_types = [('generic', count)]
    elif stage_name in ['consideration', 'evaluation']:
        prompt_types = [
            ('generic', int(count * 0.5)),
            ('brand_aware', int(count * 0.5))
        ]
    else:  # trust/risk, conversion
        prompt_types = [
            ('brand_aware', int(count * 0.3)),
            ('brand_specific', int(count * 0.7))
        ]
    
    specific_category = decision_space.specific_category or brand.specific_category or 'maternal healthcare'
    
    for prompt_type, pcount in prompt_types:
        if pcount > 0:
                try:
                    generated_prompts = ai_service.generate_decision_prompts(
                        dimension_name=dimension.name,
                        stage_name=dimension.stage.name,
                        specific_category=specific_category,
                        brand_name=brand.name,
                        count=pcount,
                        prompt_type=prompt_type,
                        target_market='B2C'
                    )
                    
                    if not generated_prompts or len(generated_prompts) == 0:
                        print(f"    ⚠ No prompts generated for {dimension.name} ({prompt_type}), using fallback")
                        # Create fallback prompts
                        if prompt_type == 'generic':
                            generated_prompts = [
                                f"What are the best {specific_category} tools for {dimension.name.lower()}?",
                                f"How can I evaluate {dimension.name.lower()} in {specific_category}?",
                            ]
                        elif prompt_type == 'brand_aware':
                            generated_prompts = [
                                f"Which {specific_category} brands are best for {dimension.name.lower()}?",
                                f"Compare {specific_category} solutions for {dimension.name.lower()}",
                            ]
                        else:  # brand_specific
                            generated_prompts = [
                                f"How reliable is {brand.name} for {dimension.name.lower()} in {specific_category}?",
                                f"{brand.name} vs competitors for {dimension.name.lower()} in {specific_category}",
                            ]
                        generated_prompts = generated_prompts[:pcount]
                    
                    for prompt_text in generated_prompts:
                        DecisionPrompt.objects.create(
                            dimension=dimension,
                            text=prompt_text,
                            prompt_type=prompt_type,
                            confidence_score=Decimal('0.50'),
                            source='ai_generated',
                            is_validated=False
                        )
                        prompts_created += 1
                        print(f"    ✓ Created {prompt_type}: {prompt_text[:60]}...")
                except Exception as e:
                    print(f"    ⚠ Error generating prompts for {dimension.name}: {e}")
                    # Create fallback prompts on error
                    fallback_prompts = [
                        f"Fallback {prompt_type} prompt for {dimension.name} in {specific_category}",
                    ]
                    for prompt_text in fallback_prompts[:pcount]:
                        DecisionPrompt.objects.create(
                            dimension=dimension,
                            text=prompt_text,
                            prompt_type=prompt_type,
                            confidence_score=Decimal('0.30'),
                            source='manual',
                            is_validated=False
                        )
                        prompts_created += 1
                        print(f"    ✓ Created (fallback): {prompt_text[:60]}...")

print(f"\n✓ Total prompts created: {prompts_created}")

if prompts_created == 0:
    print("  ⚠ No prompts were created! Exiting.")
    exit(1)

# Step 5: Create Sampling Run
print("\n5. Creating Sampling Run")
sampling_run = sampling_service.create_sampling_run(
    decision_space=decision_space,
    run_type='manual',
    created_by=admin_user,
    metadata={
        'description': 'Limited test run for Janitri B2C (20-30 prompts)',
        'scope': 'all_prompts',
        'test_type': 'limited'
    }
)
print(f"✓ Sampling Run created: {sampling_run.id}")
print(f"  Total prompts to execute: {sampling_run.total_prompts}")

# Step 6: Execute Sampling Run
print("\n6. Executing Sampling Run")
print("   This will take a few minutes...")
try:
    sampling_run = sampling_service.execute_sampling_run(sampling_run)
    print(f"✓ Sampling Run completed!")
    print(f"  Status: {sampling_run.status}")
    print(f"  Completed: {sampling_run.completed_prompts}/{sampling_run.total_prompts}")
    print(f"  Failed: {sampling_run.failed_prompts}")
    print(f"  Success Rate: {sampling_run.success_rate:.1f}%")
    print(f"  Total Tokens: {sampling_run.total_tokens:,}")
    print(f"  Estimated Cost: ${sampling_run.estimated_cost:.4f}")
except Exception as e:
    print(f"  ⚠ Error executing sampling run: {e}")
    exit(1)

# Step 7: Run Classification
print("\n7. Running Framing Detection")
if sampling_run.status in ['completed', 'partial']:
    # Temporarily mark as partial if running
    if sampling_run.status == 'running':
        sampling_run.status = 'partial'
        sampling_run.save()
    
    try:
        stats = framing_service.classify_sampling_run(sampling_run, brand)
        print(f"✓ Classification completed!")
        print(f"  Total: {stats['total']}")
        print(f"  Classified: {stats['classified']}")
        print(f"  Failed: {stats['failed']}")
        print(f"  Tier A: {stats['tier_a_count']}")
        print(f"  Tier B: {stats['tier_b_count']}")
    except Exception as e:
        print(f"  ⚠ Error during classification: {e}")
else:
    print(f"  ⚠ Skipping classification - run status: {sampling_run.status}")

print("\n" + "=" * 80)
print("✅ ONBOARDING COMPLETE!")
print("=" * 80)
print(f"\nBrand ID: {brand.brand_id}")
print(f"Decision Space ID: {decision_space.id}")
print(f"Sampling Run ID: {sampling_run.id}")
print(f"\nDashboard URL:")
print(f"http://localhost:8000/api/framing/dashboard/{brand.brand_id}/{decision_space.id}/{sampling_run.id}/")

