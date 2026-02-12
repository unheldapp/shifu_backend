"""
Script to onboard Janitri brand and create a complete decision space with sampling run.
This simulates a production-ready setup.
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.contrib.auth.models import User
from django.db import models
from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionStage, DecisionDimension, DecisionPrompt
from app.sampling.models import SamplingRun
from app.sampling.services import SamplingService
from app.decisionspace.services import OpenAIService
from decimal import Decimal

# Create or get admin user
admin_user, _ = User.objects.get_or_create(
    username='admin',
    defaults={'email': 'admin@example.com', 'is_staff': True, 'is_superuser': True}
)

print("=" * 80)
print("ONBOARDING JANITRI - PREGNANCY MONITORING COMPANY")
print("=" * 80)

# Step 1: Create Brand
print("\n1. Creating Brand: Janitri")
brand, created = Brand.objects.get_or_create(
    brand_id='janitri',
    defaults={
        'name': 'Janitri Innovations',
        'slug': 'janitri-innovations',
        'industry': 'healthcare',
        'company_size': 'small',
        'region': 'India',
        'website': 'https://mothers.janitri.in/',
        'description': 'Medical-grade advanced pregnancy monitoring devices and software solutions for hospitals and homes. Featured on Shark Tank India.',
        'onboarding_status': 'active',
        'metadata': {
            'shark_tank': True,
            'products': [
                'Baby Monitor (NAVAM)',
                'Fetal Doppler',
                'NST At Home',
                'Smart Ring',
                'Blood Pressure Monitor',
                'Fever Patch',
                'Ultrasound Gel'
            ],
            'target_audience': 'Pregnant women and new mothers',
            'value_proposition': 'Safe pregnancy monitoring from home',
            'key_features': [
                'Medical-grade accuracy',
                'Home monitoring solutions',
                'Real-time health tracking',
                '24/7 customer support'
            ]
        },
        'target_markets': ['B2B', 'B2C'],  # Janitri operates in both markets
        'specific_category': 'maternal healthcare',  # Specific category for better targeting
        'created_by': admin_user
    }
)

if created:
    print(f"✓ Brand created: {brand.name}")
else:
    print(f"✓ Brand already exists: {brand.name}")

# Step 2: Create Decision Spaces for B2B and B2C
print("\n2. Creating Decision Spaces for Janitri (B2B and B2C)")

ai_service = OpenAIService()
sampling_service = SamplingService()

# For this run, only process B2C (user requested B2C only)
target_markets_to_process = ['B2C']  # Change to brand.target_markets to process all

decision_spaces = {}
for market_type in target_markets_to_process:
    print(f"\n  Processing {market_type} market...")
    
    # Try to get existing decision space for this brand and target_market
    decision_space = DecisionSpace.objects.filter(
        brand=brand,
        target_market=market_type,
        is_active=True
    ).first()
    
    if decision_space:
        print(f"  ✓ Decision Space already exists: {decision_space} ({market_type})")
    else:
        # Get the highest version for this brand to create a new version
        max_version = DecisionSpace.objects.filter(brand=brand).aggregate(
            max_version=models.Max('version')
        )['max_version'] or 0
        
        decision_space = DecisionSpace.objects.create(
            brand=brand,
            target_market=market_type,
            version=max_version + 1,
            vertical=brand.industry,
            specific_category=brand.specific_category,
            is_active=True,
            created_by=admin_user,
            metadata={
                'description': f'Decision space for Janitri {market_type} market',
                'focus_areas': ['safety', 'medical_accuracy', 'ease_of_use', 'trust']
            }
        )
        print(f"  ✓ Decision Space created: {decision_space} ({market_type})")
    
    decision_spaces[market_type] = decision_space
    
    # Step 3: Generate Decision Stages and Dimensions using AI
    print(f"\n3. Generating Decision Stages and Dimensions for {market_type} using AI")
    if decision_space.stages.exists():
        print(f"  Stages already exist for {decision_space}. Deleting existing stages and regenerating.")
        decision_space.stages.all().delete()
    
    try:
        stages_data = ai_service.generate_decision_stages(
            brand_name=brand.name,
            brand_description=brand.description,
            target_market=market_type,
            specific_category=brand.specific_category,
            industry=brand.industry,
            website=brand.website
        )
        
        for stage_data in stages_data:
            stage, created_stage = DecisionStage.objects.get_or_create(
                decision_space=decision_space,
                name=stage_data['name'],
                defaults={
                    'order': stage_data['order'],
                    'description': stage_data.get('description', '')
                }
            )
            if created_stage:
                print(f"    ✓ Stage created: {stage.name}")
            
            for dim_data in stage_data['dimensions']:
                dim, created_dim = DecisionDimension.objects.get_or_create(
                    stage=stage,
                    name=dim_data['name'],
                    defaults={
                        'weight': Decimal(str(dim_data['weight'])),
                        'description': dim_data.get('description', '')
                    }
                )
                if created_dim:
                    print(f"      ✓ Dimension created: {stage.name} - {dim.name}")
    except Exception as e:
        print(f"  ⚠ Error generating stages/dimensions for {market_type}: {e}")
        print("  Falling back to manual stages/dimensions...")
        # Fallback to manual stages/dimensions if AI fails
        stages_data = [
            {'name': 'Awareness', 'order': 1, 'description': 'Discovering pregnancy monitoring needs and solutions'},
            {'name': 'Consideration', 'order': 2, 'description': 'Evaluating different monitoring options and features'},
            {'name': 'Comparison', 'order': 3, 'description': 'Comparing Janitri with competitors and alternatives'},
            {'name': 'Trust / Risk', 'order': 4, 'description': 'Assessing safety, medical accuracy, and reliability'},
            {'name': 'Conversion / Choice', 'order': 5, 'description': 'Making final purchase decision'},
        ]
        
        for stage_data in stages_data:
            stage, created_stage = DecisionStage.objects.get_or_create(
                decision_space=decision_space,
                name=stage_data['name'],
                defaults={
                    'order': stage_data['order'],
                    'description': stage_data['description']
                }
            )
            if created_stage:
                print(f"    ✓ Stage created (fallback): {stage.name}")

# Step 4: Generate Prompts using AI (10 per dimension)
print("\n4. Generating Prompts using AI for all decision spaces (10 per dimension)")
print("   This may take a few minutes...")

prompts_created_total = 0

for market_type, decision_space in decision_spaces.items():
    print(f"\n  Generating prompts for {market_type} decision space...")
    
    # Delete existing prompts for this decision space before generating new ones
    existing_prompts_count = DecisionPrompt.objects.filter(dimension__stage__decision_space=decision_space).count()
    if existing_prompts_count > 0:
        print(f"  Deleting {existing_prompts_count} existing prompts...")
        DecisionPrompt.objects.filter(dimension__stage__decision_space=decision_space).delete()
    
    prompts_created = 0
    dimensions = DecisionDimension.objects.filter(stage__decision_space=decision_space).order_by('stage__order', 'name')
    
    for dimension in dimensions:
        stage_name = dimension.stage.name
        dimension_name = dimension.name
        
        print(f"    Generating prompts for: {stage_name} - {dimension_name}")
        
        # Generate 10 prompts with appropriate mix based on stage
        try:
            # Determine prompt type distribution based on stage
            if stage_name.lower() == 'awareness':
                # 100% generic for awareness
                prompt_types = [('generic', 10)]
            elif stage_name.lower() == 'consideration':
                # 60% generic, 40% brand-aware
                prompt_types = [('generic', 6), ('brand_aware', 4)]
            elif stage_name.lower() == 'comparison':
                # 50% brand-aware, 50% brand-specific
                prompt_types = [('brand_aware', 5), ('brand_specific', 5)]
            else:  # trust/risk, conversion
                # 30% brand-aware, 70% brand-specific
                prompt_types = [('brand_aware', 3), ('brand_specific', 7)]
            
            # Get decision space context
            specific_category = decision_space.specific_category or brand.specific_category or 'maternal healthcare'
            target_market = decision_space.target_market or market_type
            
            for prompt_type, count in prompt_types:
                generated_prompts = ai_service.generate_decision_prompts(
                    dimension_name=dimension_name,
                    stage_name=stage_name,
                    specific_category=specific_category,
                    brand_name=brand.name,
                    count=count,
                    prompt_type=prompt_type,
                    target_market=target_market
                )
                
                for prompt_text in generated_prompts:
                    prompt, created = DecisionPrompt.objects.get_or_create(
                        dimension=dimension,
                        text=prompt_text,
                        defaults={
                            'prompt_type': prompt_type,
                            'confidence_score': Decimal('0.50'),  # Medium confidence for AI-generated
                            'source': 'ai_generated',
                            'is_validated': False
                        }
                    )
                    if created:
                        prompts_created += 1
            
        except Exception as e:
            print(f"    ⚠ Error generating prompts: {e}")
            # Create some fallback prompts
            fallback_prompts = [
                f"How does Janitri help with {dimension_name.lower()}?",
                f"What are the benefits of Janitri for {dimension_name.lower()}?",
                f"Is Janitri good for {dimension_name.lower()}?",
                f"Janitri vs competitors for {dimension_name.lower()}",
                f"Should I use Janitri for {dimension_name.lower()}?",
            ]
            for prompt_text in fallback_prompts[:5]:
                prompt, created = DecisionPrompt.objects.get_or_create(
                    dimension=dimension,
                    text=prompt_text,
                    defaults={
                        'prompt_type': 'generic',
                        'confidence_score': Decimal('0.30'),
                        'source': 'manual',
                        'is_validated': False
                    }
                )
                if created:
                    prompts_created += 1
    
    print(f"  ✓ Total prompts created for {market_type}: {prompts_created}")
    prompts_created_total += prompts_created

print(f"\n✓ Total prompts created across all markets: {prompts_created_total}")

# Step 5: Create Sampling Runs for each decision space
print("\n5. Creating Sampling Runs for each decision space")

sampling_runs = {}
for market_type, decision_space in decision_spaces.items():
    print(f"\n  Creating sampling run for {market_type}...")
    
    try:
        sampling_run = sampling_service.create_sampling_run(
            decision_space=decision_space,
            run_type='manual',
            created_by=admin_user,
            metadata={
                'description': f'Production test run for Janitri {market_type}',
                'scope': 'all_prompts',
                'test_type': 'comprehensive',
                'specific_category': brand.specific_category,
                'target_market': market_type
            }
        )
        sampling_runs[market_type] = sampling_run
        print(f"  ✓ Sampling Run created: {sampling_run.id}")
        print(f"    Total prompts to execute: {sampling_run.total_prompts}")
        print(f"    Tier A assignments: ~{int(sampling_run.total_prompts * 0.85)}")
        print(f"    Tier B assignments: ~{int(sampling_run.total_prompts * 0.15)}")
        
    except Exception as e:
        print(f"  ⚠ Error creating sampling run for {market_type}: {e}")

# Step 6: Execute Sampling Runs
print("\n6. Executing Sampling Runs")
print("   This will take several minutes as we call OpenAI API for each prompt...")
print("   Please be patient...")

for market_type, sampling_run in sampling_runs.items():
    print(f"\n  Executing sampling run for {market_type}...")
    try:
        sampling_run = sampling_service.execute_sampling_run(sampling_run)
        sampling_runs[market_type] = sampling_run
        
        print(f"  ✓ Sampling Run completed for {market_type}!")
        print(f"    Status: {sampling_run.status}")
        print(f"    Completed: {sampling_run.completed_prompts}/{sampling_run.total_prompts}")
        print(f"    Failed: {sampling_run.failed_prompts}")
        print(f"    Success Rate: {sampling_run.success_rate:.1f}%")
        print(f"    Total Tokens: {sampling_run.total_tokens:,}")
        print(f"    Estimated Cost: ${sampling_run.estimated_cost:.4f}")
        print(f"    Tier A executions: {sampling_run.tier_a_count}")
        print(f"    Tier B executions: {sampling_run.tier_b_count}")
    except Exception as e:
        print(f"  ⚠ Error executing sampling run for {market_type}: {e}")

# Step 7: Show Sample Results
print("\n7. Sample Execution Results")
print("=" * 80)

for market_type, sampling_run in sampling_runs.items():
    print(f"\n{market_type} Market Results:")
    successful_executions = sampling_run.executions.filter(status='completed')[:3]
    
    for i, execution in enumerate(successful_executions, 1):
        print(f"\n  Execution {i}:")
        print(f"    Prompt: {execution.prompt.text[:80]}...")
        print(f"    Tier: {execution.tier}")
        print(f"    Model: {execution.model}")
        print(f"    Response: {execution.response_text[:150]}...")
        print(f"    Tokens: {execution.tokens_used}")
        print(f"    Cost: ${execution.estimated_cost:.6f}")

print("\n" + "=" * 80)
print("ONBOARDING COMPLETE!")
print("=" * 80)
print(f"\nBrand ID: {brand.brand_id}")
print(f"Decision Spaces:")
for market_type, decision_space in decision_spaces.items():
    print(f"  - {market_type}: {decision_space.id}")
print(f"\nSampling Runs:")
for market_type, sampling_run in sampling_runs.items():
    print(f"  - {market_type}: {sampling_run.id}")
print(f"\nView in admin: http://localhost:8000/admin/")
print(f"API endpoints:")
print(f"  - Brand: http://localhost:8000/api/brand/brands/{brand.id}/")
for market_type, decision_space in decision_spaces.items():
    print(f"  - Decision Space ({market_type}): http://localhost:8000/api/decisionspace/spaces/{decision_space.id}/")
for market_type, sampling_run in sampling_runs.items():
    print(f"  - Sampling Run ({market_type}): http://localhost:8000/api/sampling/runs/{sampling_run.id}/")
