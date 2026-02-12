"""
Resume prompt generation for incomplete dimensions
This will complete the remaining prompts for Janitri B2C
"""
import os
import django
import sys

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.db import models
from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionDimension, DecisionPrompt
from app.brand.services import BrandEnrichmentService
from app.decisionspace.services import OpenAIService

print("=" * 80)
print("RESUMING PROMPT GENERATION FOR JANITRI B2C")
print("=" * 80)

brand = Brand.objects.filter(brand_id='janitri').first()
if not brand:
    print("✗ Brand 'janitri' not found")
    sys.exit(1)

space = DecisionSpace.objects.filter(brand=brand, is_active=True).first()
if not space:
    print("✗ Decision space not found")
    sys.exit(1)

print(f"\n✓ Brand: {brand.name}")
print(f"✓ Decision Space: {space.id} (v{space.version})")

# Get brand research context
research = brand.ai_enrichment or {}
competitors = []
from app.decisionspace.models import CompetitorContext
for comp in CompetitorContext.objects.filter(decision_space=space):
    competitors.append({
        'name': comp.name,
        'type': comp.competitor_type,
    })

print(f"✓ Brand research context available: {bool(research)}")
print(f"✓ Competitors: {len(competitors)}")

# Find incomplete dimensions
incomplete_dimensions = []
for dim in DecisionDimension.objects.filter(stage__decision_space=space).order_by('stage__order', 'name'):
    prompt_count = DecisionPrompt.objects.filter(dimension=dim).count()
    if prompt_count == 0:
        incomplete_dimensions.append(dim)
        print(f"\n⏳ Missing prompts: {dim.stage.name} > {dim.name}")

if not incomplete_dimensions:
    print("\n✓ All dimensions have prompts!")
    sys.exit(0)

print(f"\n📋 Found {len(incomplete_dimensions)} incomplete dimensions")
print("\n" + "=" * 80)
print("GENERATING PROMPTS FOR INCOMPLETE DIMENSIONS")
print("=" * 80)

ai_service = OpenAIService()
enrichment_service = BrandEnrichmentService()

specific_category = brand.specific_category or 'maternal healthcare'
target_market = brand.target_markets[0] if brand.target_markets else 'B2C'

total_created = 0

for dim in incomplete_dimensions:
    stage_name = dim.stage.name
    print(f"\n[{dim.stage.order}. {stage_name}] {dim.name}")
    print(f"  Weight: {dim.weight}")
    
    # Determine prompt type mix
    prompt_types = enrichment_service._get_prompt_type_mix(stage_name)
    print(f"  Prompt types: {', '.join(prompt_types)}")
    
    for pt_idx, prompt_type in enumerate(prompt_types):
        n_types = len(prompt_types)
        if n_types == 1:
            can_n, exp_n, str_n = 6, 5, 2
        elif pt_idx == 0:
            can_n, exp_n, str_n = 4, 3, 1
        else:
            can_n, exp_n, str_n = 3, 2, 1
        
        print(f"    Generating {prompt_type} prompts: {can_n} canonical, {exp_n} exploratory, {str_n} stress")
        
        try:
            stratified = ai_service.generate_stratified_prompts(
                dimension_name=dim.name,
                stage_name=stage_name,
                specific_category=specific_category,
                brand_name=brand.name,
                prompt_type=prompt_type,
                target_market=target_market,
                brand_context=research,
                competitors=competitors,
                dimension_description=dim.description,
                brand_location=brand.location_display or '',
                primary_audience=brand.primary_audience or '',
                pricing_tier=brand.pricing_tier or '',
                canonical_count=can_n,
                exploratory_count=exp_n,
                stress_count=str_n,
            )
            
            created_for_type = 0
            for role_key in ['canonical', 'exploratory', 'stress']:
                for item in stratified.get(role_key, []):
                    DecisionPrompt.objects.create(
                        dimension=dim,
                        text=item['text'],
                        prompt_type=prompt_type,
                        prompt_set_role=role_key,
                        intent_type=item['intent_type'],
                        confidence_score=item['confidence_score'],
                        confidence_inputs=item['confidence_inputs'],
                        source='ai_generated',
                        is_validated=False,
                        metadata={
                            'generation_version': 'v4_auto_enrichment_resume',
                            'had_brand_context': bool(research.get('brand_summary')),
                            'competitor_count': len(competitors),
                            'brand_location': brand.location_display,
                        },
                    )
                    created_for_type += 1
                    total_created += 1
            
            print(f"    ✓ Created {created_for_type} prompts for {prompt_type}")
            
        except Exception as exc:
            print(f"    ✗ Error generating {prompt_type} prompts: {exc}")
            import traceback
            traceback.print_exc()

print("\n" + "=" * 80)
print(f"COMPLETED: Generated {total_created} new prompts")
print("=" * 80)

# Update enrichment status
final_count = DecisionPrompt.objects.filter(dimension__stage__decision_space=space).count()
all_dims = DecisionDimension.objects.filter(stage__decision_space=space).count()
dims_with_prompts = DecisionDimension.objects.filter(
    stage__decision_space=space
).annotate(
    prompt_count=models.Count('prompts')
).filter(prompt_count__gt=0).count()

print(f"\nFinal Status:")
print(f"  Total Prompts: {final_count}")
print(f"  Dimensions with prompts: {dims_with_prompts}/{all_dims}")

if dims_with_prompts == all_dims:
    brand.enrichment_status = 'completed'
    brand.save(update_fields=['enrichment_status'])
    print(f"\n✓ All dimensions complete! Enrichment status updated to 'completed'")
else:
    print(f"\n⏳ Still {all_dims - dims_with_prompts} dimensions without prompts")

