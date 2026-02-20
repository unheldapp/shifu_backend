#!/usr/bin/env python
"""
Onboard Janitri with limited prompts (10-20 total) and verbose output.
"""
import os
import django
import sys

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

def log(message, level="INFO"):
    """Verbose logging."""
    prefix = {
        "INFO": "ℹ️",
        "SUCCESS": "✅",
        "ERROR": "❌",
        "WARNING": "⚠️",
        "PROGRESS": "🔄"
    }.get(level, "•")
    print(f"{prefix} {message}")
    sys.stdout.flush()

print("=" * 80)
print("ONBOARDING JANITRI (VERBOSE - 10-20 PROMPTS)")
print("=" * 80)

# Step 1: Get Brand
log("Step 1: Getting Brand: Janitri", "INFO")
try:
    brand = Brand.objects.get(brand_id='janitri')
    log(f"Brand found: {brand.name}", "SUCCESS")
except Brand.DoesNotExist:
    log("Janitri brand not found. Please create it first.", "ERROR")
    exit(1)

ai_service = OpenAIService()
sampling_service = SamplingService()
framing_service = FramingDetectionService()

# Step 2: Create Decision Space for B2C
log("Step 2: Creating Decision Space for B2C", "INFO")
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
    log(f"Decision Space created: {decision_space.id}", "SUCCESS")
else:
    log(f"Decision Space already exists: {decision_space.id}", "INFO")
    DecisionStage.objects.filter(decision_space=decision_space).delete()
    log("Cleaned up existing stages/dimensions/prompts", "SUCCESS")

# Step 3: Generate Stages using AI
log("Step 3: Generating Decision Stages using AI", "INFO")
stages_data = None
try:
    log("Calling OpenAI API to generate stages...", "PROGRESS")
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
    log(f"AI generated {len(stages_data)} stages", "SUCCESS")
except Exception as e:
    log(f"Error generating stages: {e}", "WARNING")
    log("Using fallback default stages...", "INFO")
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

log(f"Creating {len(stages_data)} stages in database...", "PROGRESS")
for stage_data in stages_data:
    stage = DecisionStage.objects.create(
        decision_space=decision_space,
        name=stage_data['name'],
        order=stage_data['order'],
        description=stage_data.get('description', '')
    )
    log(f"  Stage created: {stage.name}", "SUCCESS")
    
    for dim_data in stage_data['dimensions']:
        DecisionDimension.objects.create(
            stage=stage,
            name=dim_data['name'],
            weight=Decimal(str(dim_data['weight'])),
            description=dim_data.get('description', '')
        )
        log(f"    Dimension created: {dim_data['name']}", "SUCCESS")

# Step 4: Generate Limited Prompts (10-20 total)
log("Step 4: Generating Limited Prompts (10-20 total)", "INFO")
dimensions = DecisionDimension.objects.filter(stage__decision_space=decision_space).order_by('stage__order', 'name')
total_dimensions = dimensions.count()

# Calculate prompts per dimension to get ~15 total
target_total = 15
prompts_per_dimension = max(1, target_total // total_dimensions) if total_dimensions > 0 else 1
remaining_prompts = target_total - (prompts_per_dimension * total_dimensions)

log(f"Total dimensions: {total_dimensions}", "INFO")
log(f"Target prompts: {target_total}", "INFO")
log(f"Prompts per dimension: {prompts_per_dimension}", "INFO")
log(f"Remaining to distribute: {remaining_prompts}", "INFO")

prompts_created = 0
for i, dimension in enumerate(dimensions):
    count = prompts_per_dimension + (1 if i < remaining_prompts else 0)
    log(f"\nProcessing dimension: {dimension.name} (Stage: {dimension.stage.name})", "PROGRESS")
    log(f"  Target: {count} prompts", "INFO")
    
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
            log(f"  Generating {pcount} {prompt_type} prompts...", "PROGRESS")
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
                    log(f"    No prompts generated, using fallback", "WARNING")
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
                    else:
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
                    log(f"    ✓ Created: {prompt_text[:70]}...", "SUCCESS")
            except Exception as e:
                log(f"    Error: {e}", "ERROR")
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
                    log(f"    ✓ Created (fallback): {prompt_text[:70]}...", "SUCCESS")

log(f"\nTotal prompts created: {prompts_created}", "SUCCESS")

if prompts_created == 0:
    log("No prompts were created! Exiting.", "ERROR")
    exit(1)

# Step 5: Create Sampling Run
log("\nStep 5: Creating Sampling Run", "INFO")
sampling_run = sampling_service.create_sampling_run(
    decision_space=decision_space,
    run_type='manual',
    created_by=admin_user,
    metadata={
        'description': 'Limited test run for Janitri B2C (10-20 prompts)',
        'scope': 'all_prompts',
        'test_type': 'limited'
    }
)
log(f"Sampling Run created: {sampling_run.id}", "SUCCESS")
log(f"Total prompts to execute: {sampling_run.total_prompts}", "INFO")

# Step 6: Execute Sampling Run
log("\nStep 6: Executing Sampling Run", "INFO")
log("This will call OpenAI API for each prompt...", "PROGRESS")
try:
    execution_count = 0
    total_prompts = sampling_run.total_prompts
    
    # Execute manually with progress updates
    executions = sampling_run.executions.filter(status='pending').order_by('id')
    for execution in executions:
        execution_count += 1
        log(f"  [{execution_count}/{total_prompts}] Executing: {execution.prompt.text[:60]}...", "PROGRESS")
        try:
            sampling_service._execute_prompt(execution)
            if execution.status == 'completed':
                log(f"    ✓ Completed (Tier {execution.tier}, {execution.tokens_used} tokens)", "SUCCESS")
            else:
                log(f"    ✗ Failed: {execution.error_message}", "ERROR")
        except Exception as e:
            log(f"    ✗ Error: {e}", "ERROR")
    
    # Refresh run status
    sampling_run.refresh_from_db()
    log(f"\nSampling Run completed!", "SUCCESS")
    log(f"  Status: {sampling_run.status}", "INFO")
    log(f"  Completed: {sampling_run.completed_prompts}/{sampling_run.total_prompts}", "INFO")
    log(f"  Failed: {sampling_run.failed_prompts}", "INFO")
    log(f"  Success Rate: {sampling_run.success_rate:.1f}%", "INFO")
    log(f"  Total Tokens: {sampling_run.total_tokens:,}", "INFO")
    log(f"  Estimated Cost: ${sampling_run.estimated_cost:.4f}", "INFO")
except Exception as e:
    log(f"Error executing sampling run: {e}", "ERROR")
    import traceback
    traceback.print_exc()
    exit(1)

# Step 7: Run Classification
log("\nStep 7: Running Framing Detection", "INFO")
if sampling_run.status in ['completed', 'partial']:
    if sampling_run.status == 'running':
        sampling_run.status = 'partial'
        sampling_run.save()
    
    try:
        log("Classifying responses...", "PROGRESS")
        stats = framing_service.classify_sampling_run(sampling_run, brand)
        log(f"Classification completed!", "SUCCESS")
        log(f"  Total: {stats['total']}", "INFO")
        log(f"  Classified: {stats['classified']}", "INFO")
        log(f"  Failed: {stats['failed']}", "INFO")
        log(f"  Tier A: {stats['tier_a_count']}", "INFO")
        log(f"  Tier B: {stats['tier_b_count']}", "INFO")
    except Exception as e:
        log(f"Error during classification: {e}", "ERROR")
        import traceback
        traceback.print_exc()
else:
    log(f"Skipping classification - run status: {sampling_run.status}", "WARNING")

# Step 8: Show Results
log("\nStep 8: Results Summary", "INFO")
print("\n" + "=" * 80)
print("RESULTS SUMMARY")
print("=" * 80)

from app.framing.models import DecisionSignal
from django.db.models import Count

signals = DecisionSignal.objects.filter(sampling_run=sampling_run, brand=brand)
log(f"\nTotal Decision Signals: {signals.count()}", "INFO")

if signals.exists():
    # Framing breakdown
    framing_counts = signals.values('framing').annotate(count=Count('id'))
    log("\nFraming Breakdown:", "INFO")
    for item in framing_counts:
        log(f"  {item['framing']}: {item['count']}", "INFO")
    
    # Brand mention breakdown
    mention_counts = signals.values('brand_mentioned').annotate(count=Count('id'))
    log("\nBrand Mention Breakdown:", "INFO")
    for item in mention_counts:
        log(f"  {item['brand_mentioned']}: {item['count']}", "INFO")
    
    # Omission count
    omission_count = signals.filter(omission_flag=True).count()
    log(f"\nOmissions Detected: {omission_count}", "INFO")
    
    # Sample signals
    log("\nSample Signals (first 5):", "INFO")
    for signal in signals[:5]:
        log(f"  - {signal.framing} ({signal.brand_mentioned}): {signal.prompt.text[:60]}...", "INFO")
        log(f"    Confidence: {signal.confidence_score}, Tier: {signal.classification_tier}", "INFO")

print("\n" + "=" * 80)
print("✅ ONBOARDING COMPLETE!")
print("=" * 80)
print(f"\nBrand ID: {brand.brand_id}")
print(f"Decision Space ID: {decision_space.id}")
print(f"Sampling Run ID: {sampling_run.id}")
print(f"\nDashboard URL:")
print(f"http://localhost:8000/api/framing/dashboard/{brand.brand_id}/{decision_space.id}/{sampling_run.id}/")


