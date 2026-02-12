#!/usr/bin/env python
"""
Stratified Prompt Regeneration for Janitri
===========================================
Uses the 3-phase stratified pipeline:
  Phase 1 — Research brand context + discover competitors (web search)
  Phase 2 — Stratified generation (canonical + exploratory + stress)
  Phase 3 — Quality filtering, intent classification, confidence scoring

Generates ~15 prompts per dimension:
  • 6 canonical  (12-22 words, single intent, neutral — for weekly scoring)
  • 5 exploratory (persona-driven, emotional, scenario-based — for insights)
  • 2 stress     (panic / edge-case — for monthly fear-narrative analysis)
"""
import os
import sys
import django
from decimal import Decimal

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.decisionspace.models import (
    DecisionSpace, DecisionDimension, DecisionPrompt,
)
from app.brand.models import Brand
from app.decisionspace.services import OpenAIService


# ── Configuration ───────────────────────────────────────────────────────
BRAND_ID = 'janitri'
CANONICAL_PER_DIM = 6
EXPLORATORY_PER_DIM = 5
STRESS_PER_DIM = 2
# ────────────────────────────────────────────────────────────────────────


def get_prompt_type_mix(stage_name: str):
    """
    Decide the mix of generic / brand_aware / brand_specific prompts
    based on the buyer-journey stage.
    Returns list of prompt_type strings (one per call to generate_stratified_prompts).
    """
    s = stage_name.lower()
    if 'awareness' in s:
        return ['generic']
    elif 'consideration' in s:
        return ['generic', 'brand_aware']
    elif 'comparison' in s:
        return ['brand_aware', 'brand_specific']
    else:  # trust/risk, conversion, anything else
        return ['brand_aware', 'brand_specific']


def main():
    # ── Step 0: Load brand & decision space ──
    print("=" * 80)
    print("STRATIFIED PROMPT REGENERATION — JANITRI")
    print("=" * 80)

    try:
        brand = Brand.objects.get(brand_id=BRAND_ID)
    except Brand.DoesNotExist:
        print(f"\n✗ Brand '{BRAND_ID}' not found.")
        sys.exit(1)

    decision_space = DecisionSpace.objects.filter(
        brand=brand, is_active=True,
    ).first()
    if not decision_space:
        print(f"\n✗ No active decision space for {brand.name}.")
        sys.exit(1)

    print(f"\n✓ Brand: {brand.name}")
    print(f"✓ Decision Space: {decision_space} (v{decision_space.version})")

    ai = OpenAIService()

    # ── Phase 1: Research ──
    print("\n" + "─" * 60)
    print("PHASE 1 — Research & Context Gathering")
    print("─" * 60)

    products = brand.key_products or (brand.metadata.get('products', []) if brand.metadata else [])
    specific_category = (
        decision_space.specific_category
        or brand.specific_category
        or 'maternal healthcare'
    )
    brand_location = brand.location_display if hasattr(brand, 'location_display') else ''
    primary_audience = brand.primary_audience if hasattr(brand, 'primary_audience') else ''
    pricing_tier = brand.pricing_tier if hasattr(brand, 'pricing_tier') else ''

    print(f"  Location: {brand_location or 'N/A'}")
    print(f"  Audience: {primary_audience[:80] or 'N/A'}")
    print(f"  Pricing: {pricing_tier or 'N/A'}")

    print(f"\n  Researching {brand.name} via web search …")
    brand_context = ai.research_brand_context(
        brand_name=brand.name,
        specific_category=specific_category,
        website=brand.website or '',
        products=products,
        description=brand.description or '',
    )
    print(f"  ✓ Brand summary: {brand_context.get('brand_summary', '')[:120]}…")
    print(f"  ✓ Products found: {len(brand_context.get('products', []))}")
    print(f"  ✓ Buyer concerns: {brand_context.get('buyer_concerns', [])[:5]}")

    print(f"\n  Discovering competitors …")
    competitors = ai.discover_competitors(
        brand_name=brand.name,
        specific_category=specific_category,
        decision_space=decision_space,
    )
    comp_names = [c['name'] for c in competitors if c.get('name')]
    print(f"  ✓ Competitors: {comp_names[:8]}")

    # ── Delete old prompts ──
    old_count = DecisionPrompt.objects.filter(
        dimension__stage__decision_space=decision_space,
    ).count()
    if old_count:
        print(f"\n  Deleting {old_count} old prompts …")
        DecisionPrompt.objects.filter(
            dimension__stage__decision_space=decision_space,
        ).delete()

    # ── Phase 2 + 3: Stratified Generation ──
    print("\n" + "─" * 60)
    print("PHASE 2 + 3 — Stratified Generation & Quality Filtering")
    print("─" * 60)

    dimensions = (
        DecisionDimension.objects
        .filter(stage__decision_space=decision_space)
        .select_related('stage')
        .order_by('stage__order', 'id')
    )

    target_market = decision_space.target_market or 'B2C'
    total_created = {'canonical': 0, 'exploratory': 0, 'stress': 0}

    for dim in dimensions:
        stage_name = dim.stage.name
        print(f"\n  ┌─ {stage_name} → {dim.name} "
              f"(weight: {dim.weight})")

        prompt_types = get_prompt_type_mix(stage_name)

        # Split counts across prompt types
        # For single type: all counts go there
        # For two types: split roughly evenly
        for pt_idx, prompt_type in enumerate(prompt_types):
            n_types = len(prompt_types)
            # Distribute counts across prompt types
            if n_types == 1:
                can_n, exp_n, str_n = CANONICAL_PER_DIM, EXPLORATORY_PER_DIM, STRESS_PER_DIM
            elif pt_idx == 0:
                can_n = CANONICAL_PER_DIM // 2 + CANONICAL_PER_DIM % 2
                exp_n = EXPLORATORY_PER_DIM // 2 + EXPLORATORY_PER_DIM % 2
                str_n = STRESS_PER_DIM // 2 + STRESS_PER_DIM % 2
            else:
                can_n = CANONICAL_PER_DIM // 2
                exp_n = EXPLORATORY_PER_DIM // 2
                str_n = STRESS_PER_DIM // 2

            if can_n + exp_n + str_n == 0:
                continue

            print(f"  │  [{prompt_type}] generating: "
                  f"{can_n} canonical + {exp_n} exploratory + {str_n} stress")

            try:
                stratified = ai.generate_stratified_prompts(
                    dimension_name=dim.name,
                    stage_name=stage_name,
                    specific_category=specific_category,
                    brand_name=brand.name,
                    prompt_type=prompt_type,
                    target_market=target_market,
                    brand_context=brand_context,
                    competitors=competitors,
                    dimension_description=dim.description,
                    canonical_count=can_n,
                    exploratory_count=exp_n,
                    stress_count=str_n,
                    brand_location=brand_location,
                    primary_audience=primary_audience,
                    pricing_tier=pricing_tier,
                )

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
                                'generation_version': 'v3_stratified_pipeline',
                                'had_brand_context': bool(brand_context.get('brand_summary')),
                                'competitor_count': len(comp_names),
                            },
                        )
                        total_created[role_key] += 1
                        tag = role_key[0].upper()  # C / E / S
                        print(f"  │  [{tag}] {item['text'][:72]}…")

            except Exception as exc:
                print(f"  │  ✗ Error: {exc}")

        dim_total = sum(
            DecisionPrompt.objects.filter(
                dimension=dim, prompt_set_role=r,
            ).count()
            for r in ['canonical', 'exploratory', 'stress']
        )
        print(f"  └─ {dim_total} prompts for {dim.name}")

    # ── Summary ──
    print("\n" + "=" * 80)
    print("SUMMARY")
    print("=" * 80)

    from django.db.models import Count

    grand_total = sum(total_created.values())
    print(f"\n  Total prompts created: {grand_total}")
    print(f"    Canonical:    {total_created['canonical']}")
    print(f"    Exploratory:  {total_created['exploratory']}")
    print(f"    Stress:       {total_created['stress']}")
    print(f"  Dimensions processed: {dimensions.count()}")

    by_type = (
        DecisionPrompt.objects
        .filter(dimension__stage__decision_space=decision_space)
        .values('prompt_type')
        .annotate(n=Count('id'))
    )
    print(f"\n  Breakdown by prompt_type:")
    for row in by_type:
        print(f"    {row['prompt_type']:20s} — {row['n']}")

    by_role = (
        DecisionPrompt.objects
        .filter(dimension__stage__decision_space=decision_space)
        .values('prompt_set_role')
        .annotate(n=Count('id'))
    )
    print(f"\n  Breakdown by prompt_set_role:")
    for row in by_role:
        print(f"    {row['prompt_set_role']:20s} — {row['n']}")

    by_intent = (
        DecisionPrompt.objects
        .filter(dimension__stage__decision_space=decision_space)
        .values('intent_type')
        .annotate(n=Count('id'))
    )
    print(f"\n  Breakdown by intent_type:")
    for row in by_intent:
        print(f"    {row['intent_type']:20s} — {row['n']}")

    # Show samples per role
    for role in ['canonical', 'exploratory', 'stress']:
        print(f"\n  ── {role.upper()} SAMPLES ──")
        samples = (
            DecisionPrompt.objects
            .filter(
                dimension__stage__decision_space=decision_space,
                prompt_set_role=role,
            ).order_by('?')[:4]
        )
        for p in samples:
            wc = len(p.text.split())
            print(f"    [{p.intent_type:>8}] [{p.prompt_type:>14}] "
                  f"(conf={p.confidence_score}, {wc}w) {p.text[:80]}")

    print("\n" + "=" * 80)
    print("✅  Stratified prompt regeneration complete!")
    print("=" * 80)


if __name__ == '__main__':
    main()
