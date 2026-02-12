#!/usr/bin/env python
"""
Universal Brand Onboarding Script (V2)
=======================================
Supports B2B/B2C market isolation:
- User picks markets: B2B, B2C, or both
- Each market gets a completely separate decision space
- Market-scoped stage templates, personas, and prompt generation
- Batch generation for cost optimization
- Naturalness scoring + cross-contamination gate

Usage:
    python onboard_brand.py
    (Interactive — prompts for brand details and market selection)
"""
import os
import sys
import django
from decimal import Decimal

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.contrib.auth.models import User
from django.db import models
from app.brand.models import Brand
from app.decisionspace.models import (
    DecisionSpace, DecisionStage, DecisionDimension, DecisionPrompt,
)
from app.decisionspace.services import OpenAIService


def get_or_create_admin():
    admin, _ = User.objects.get_or_create(
        username='admin',
        defaults={'email': 'admin@example.com', 'is_staff': True, 'is_superuser': True},
    )
    return admin


def select_markets():
    """Let user pick target markets (Improvement #1)."""
    print("\n📊 Target Market Selection:")
    print("  [1] B2C only (consumer-facing)")
    print("  [2] B2B only (business/institutional)")
    print("  [3] Both B2B and B2C (separate decision spaces)")
    choice = input("\nSelect (1/2/3): ").strip()
    if choice == '1':
        return ['B2C']
    elif choice == '2':
        return ['B2B']
    elif choice == '3':
        return ['B2B', 'B2C']
    else:
        print("Invalid choice, defaulting to B2C")
        return ['B2C']


def onboard_brand(brand: Brand, markets: list, admin_user: User):
    """Onboard a brand with market-isolated decision spaces."""
    ai_service = OpenAIService()

    # Research brand context once (shared across markets)
    print("\n🔍 Researching brand context...")
    brand_context = ai_service.research_brand_context(
        brand_name=brand.name,
        specific_category=brand.specific_category or brand.industry,
        website=brand.website,
        products=brand.key_products,
        description=brand.description,
    )
    print(f"  ✓ Brand summary: {brand_context.get('brand_summary', 'N/A')[:100]}...")

    for market_type in markets:
        print(f"\n{'=' * 60}")
        print(f"  CREATING {market_type} DECISION SPACE")
        print(f"{'=' * 60}")

        # Get or create decision space (Improvement #1: separate per market)
        ds = DecisionSpace.objects.filter(brand=brand, target_market=market_type, is_active=True).first()
        if ds:
            print(f"  ✓ Decision space exists: v{ds.version}")
            # Clean existing data for regeneration
            ds.stages.all().delete()
        else:
            max_v = DecisionSpace.objects.filter(brand=brand).aggregate(
                m=models.Max('version')
            )['m'] or 0
            ds = DecisionSpace.objects.create(
                brand=brand, target_market=market_type, version=max_v + 1,
                vertical=brand.industry,
                specific_category=brand.specific_category,
                is_active=True, created_by=admin_user,
                metadata={'pipeline_version': 'v2_market_isolated'},
            )
            print(f"  ✓ Decision space created: v{ds.version}")

        # Discover market-scoped competitors (Improvement #2)
        print(f"\n  🔍 Discovering {market_type} competitors...")
        competitors = ai_service.discover_competitors(
            brand_name=brand.name,
            specific_category=brand.specific_category or brand.industry,
            decision_space=ds,
            target_market=market_type,
        )
        print(f"  ✓ Found {len(competitors)} competitors")

        # Generate market-scoped stages (Improvement #2)
        print(f"\n  📋 Generating {market_type} decision stages...")
        stages_data = ai_service.generate_decision_stages(
            brand_name=brand.name,
            brand_description=brand.description,
            target_market=market_type,
            specific_category=brand.specific_category or brand.industry,
            industry=brand.industry,
            website=brand.website,
        )

        if not stages_data:
            print("  ⚠ AI stage generation failed, using defaults")
            from app.decisionspace.services import B2B_STAGES, B2C_STAGES
            templates = B2B_STAGES if market_type == 'B2B' else B2C_STAGES
            stages_data = [
                {'name': n, 'order': i+1, 'description': d, 'dimensions': [
                    {'name': 'Key Factor', 'weight': 0.50, 'description': f'Primary factor at {n}'},
                    {'name': 'Secondary Factor', 'weight': 0.50, 'description': f'Secondary factor at {n}'},
                ]}
                for i, (n, d) in enumerate(templates)
            ]

        # Create stages and dimensions
        for stage_data in stages_data:
            stage, _ = DecisionStage.objects.get_or_create(
                decision_space=ds, name=stage_data['name'],
                defaults={'order': stage_data['order'], 'description': stage_data.get('description', '')},
            )
            print(f"    Stage: {stage.name}")
            for dim_data in stage_data.get('dimensions', []):
                dim, _ = DecisionDimension.objects.get_or_create(
                    stage=stage, name=dim_data['name'],
                    defaults={'weight': Decimal(str(dim_data['weight'])), 'description': dim_data.get('description', '')},
                )
                print(f"      Dimension: {dim.name} (w={dim.weight})")

        # Generate prompts using UNIFIED BATCH (all roles × all dims per stage)
        # Just 2 API calls per stage: 1 generation + 1 naturalness scoring
        print(f"\n  🤖 Generating prompts (unified batch mode)...")
        total_prompts = 0

        for stage in ds.stages.all().order_by('order'):
            dims = list(stage.dimensions.all())
            if not dims:
                continue

            # Determine prompt type mix based on stage position
            stage_order = stage.order
            total_stages = ds.stages.count()
            if stage_order <= total_stages * 0.2:
                prompt_types = ['generic']
            elif stage_order <= total_stages * 0.5:
                prompt_types = ['generic', 'brand_aware']
            else:
                prompt_types = ['brand_aware', 'brand_specific']

            dim_specs = [{'name': d.name, 'description': d.description} for d in dims]
            dim_lookup = {d.name: d for d in dims}

            for prompt_type in prompt_types:
                # Unified batch: one generation call + one scoring call for ALL dims × ALL roles
                batch_result = ai_service.generate_stratified_stage_batch(
                    stage_name=stage.name, dimensions=dim_specs,
                    specific_category=brand.specific_category or brand.industry,
                    brand_name=brand.name, prompt_type=prompt_type,
                    target_market=market_type, brand_context=brand_context,
                    competitors=competitors,
                    canonical_per_dim=6, exploratory_per_dim=5, stress_per_dim=2,
                    brand_location=brand.location_display,
                    primary_audience=brand.primary_audience,
                    pricing_tier=brand.pricing_tier,
                )

                for dim_name, roles_data in batch_result.items():
                    dim_obj = dim_lookup.get(dim_name)
                    if not dim_obj:
                        continue
                    for role, prompt_items in roles_data.items():
                        for item in prompt_items:
                            text = item['text'] if isinstance(item, dict) else item
                            _, created = DecisionPrompt.objects.get_or_create(
                                dimension=dim_obj, text=text,
                                defaults={
                                    'prompt_type': prompt_type,
                                    'prompt_set_role': role,
                                    'intent_type': item.get('intent_type', 'explain') if isinstance(item, dict) else 'explain',
                                    'confidence_score': item.get('confidence_score', Decimal('0.50')) if isinstance(item, dict) else Decimal('0.50'),
                                    'confidence_inputs': item.get('confidence_inputs', {}) if isinstance(item, dict) else {},
                                    'source': 'ai_generated',
                                    'is_validated': False,
                                    'metadata': {
                                        'pipeline_version': 'v2_unified_batch',
                                        'target_market': market_type,
                                    },
                                },
                            )
                            if created:
                                total_prompts += 1

            print(f"    {stage.name}: done")

        print(f"\n  ✅ {market_type} complete: {total_prompts} prompts created")

    # Update brand status
    brand.onboarding_status = 'active'
    brand.save()
    print(f"\n✅ Onboarding complete for {brand.name}!")


def main():
    print("=" * 60)
    print("  BRAND ONBOARDING (V2 — Market Isolated)")
    print("=" * 60)

    admin = get_or_create_admin()
    markets = select_markets()

    brand_id = input("\nBrand ID (e.g., 'janitri'): ").strip()
    if not brand_id:
        print("Brand ID required")
        sys.exit(1)

    try:
        brand = Brand.objects.get(brand_id=brand_id)
        print(f"✓ Found existing brand: {brand.name}")
    except Brand.DoesNotExist:
        print(f"Brand '{brand_id}' not found. Create it first via admin or API.")
        sys.exit(1)

    # Update brand's target_markets
    brand.target_markets = markets
    brand.save()

    onboard_brand(brand, markets, admin)


if __name__ == '__main__':
    main()
