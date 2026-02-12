"""
Brand Enrichment Service
========================

Runs automatically when a brand is onboarded. Performs:

1. AI Web Research    — Gathers brand intelligence (summary, market position,
                        differentiators, buyer concerns, review themes)
2. Competitor Discovery — Finds real competitors (region-aware) via web search
3. Brand Profile Fill  — Enriches missing fields (value_proposition,
                         primary_audience) using AI
4. Decision Space Init — Auto-creates the first Decision Space with stages,
                         dimensions, and stratified prompts

The full pipeline is orchestrated by `enrich_brand()`.
"""
import logging
from typing import Dict, Any, List, Optional

from django.utils import timezone
from django.db import transaction

from .models import Brand

logger = logging.getLogger(__name__)


class BrandEnrichmentService:
    """
    AI-powered brand enrichment that runs at onboarding time.
    Feeds into prompt generation, competitor tracking, and influence scoring.
    """

    def __init__(self):
        from app.decisionspace.services import OpenAIService
        self._ai = OpenAIService()

    # ═══════════════════════════════════════════════════════════════════════
    #  Public API
    # ═══════════════════════════════════════════════════════════════════════

    def enrich_brand(self, brand: Brand) -> Dict[str, Any]:
        """
        Full enrichment pipeline for a brand.

        Steps:
          1. AI brand research (web search → structured profile)
          2. Region-aware competitor discovery
          3. Fill missing brand fields from AI research
          4. Auto-create decision space + generate prompts

        Returns a summary dict with enrichment results.
        """
        logger.info("Starting enrichment for brand: %s", brand.name)
        brand.enrichment_status = 'running'
        brand.save(update_fields=['enrichment_status'])

        summary: Dict[str, Any] = {
            'brand': brand.name,
            'steps_completed': [],
            'errors': [],
        }

        try:
            # ── Step 1: AI Research ──
            research = self._research_brand(brand)
            summary['research'] = {
                'brand_summary': research.get('brand_summary', '')[:200],
                'products_found': len(research.get('products', [])),
                'buyer_concerns': len(research.get('buyer_concerns', [])),
            }
            summary['steps_completed'].append('research')

            # ── Step 2: Competitor Discovery ──
            competitors = self._discover_competitors(brand, research)
            summary['competitors'] = [c['name'] for c in competitors]
            summary['steps_completed'].append('competitor_discovery')

            # ── Step 3: Fill Brand Profile ──
            self._fill_brand_profile(brand, research, competitors)
            summary['steps_completed'].append('profile_fill')

            # ── Step 4: Auto-create Decision Space + Prompts ──
            space_result = self._auto_create_decision_space(brand, research, competitors)
            summary['decision_space'] = space_result
            summary['steps_completed'].append('decision_space_creation')

            # Mark enrichment complete
            brand.enrichment_status = 'completed'
            brand.enriched_at = timezone.now()
            brand.save(update_fields=['enrichment_status', 'enriched_at'])

            logger.info("Enrichment complete for %s: %s", brand.name, summary['steps_completed'])

        except Exception as exc:
            logger.exception("Enrichment failed for %s: %s", brand.name, exc)
            brand.enrichment_status = 'failed'
            brand.save(update_fields=['enrichment_status'])
            summary['errors'].append(str(exc))

        return summary

    # ═══════════════════════════════════════════════════════════════════════
    #  Step 1: AI Brand Research
    # ═══════════════════════════════════════════════════════════════════════

    def _research_brand(self, brand: Brand) -> Dict[str, Any]:
        """Use AI + web search to build a comprehensive brand profile."""
        logger.info("[%s] Step 1: AI brand research", brand.name)

        specific_category = brand.specific_category or brand.get_industry_display()
        products = brand.key_products or []

        # Include location context in the research query
        location_hint = ''
        if brand.country:
            location_hint = f" based in {brand.country}"
            if brand.city:
                location_hint = f" based in {brand.city}, {brand.country}"

        research = self._ai.research_brand_context(
            brand_name=brand.name,
            specific_category=specific_category,
            website=brand.website or '',
            products=products,
            description=(brand.description or '') + location_hint,
        )

        # Store full research in ai_enrichment
        brand.ai_enrichment = research
        brand.save(update_fields=['ai_enrichment'])

        return research

    # ═══════════════════════════════════════════════════════════════════════
    #  Step 2: Region-Aware Competitor Discovery
    # ═══════════════════════════════════════════════════════════════════════

    def _discover_competitors(
        self, brand: Brand, research: Dict[str, Any]
    ) -> List[Dict[str, str]]:
        """
        Discover competitors using AI, factoring in the brand's location
        and operating regions for geo-specific results.
        """
        logger.info("[%s] Step 2: Competitor discovery", brand.name)

        specific_category = brand.specific_category or brand.get_industry_display()

        # Build region-aware search query
        region_context = ''
        if brand.country:
            region_context = f" in {brand.country}"
        if brand.operating_regions:
            region_context += f" (operating in: {', '.join(brand.operating_regions[:5])})"

        # Seed with user-provided known competitors
        seed_competitors = brand.known_competitors or []

        competitors = self._ai.discover_competitors_enriched(
            brand_name=brand.name,
            specific_category=specific_category,
            region_context=region_context,
            seed_competitors=seed_competitors,
            brand_products=brand.key_products or research.get('products', []),
        )

        return competitors

    # ═══════════════════════════════════════════════════════════════════════
    #  Step 3: Fill Missing Brand Fields
    # ═══════════════════════════════════════════════════════════════════════

    def _fill_brand_profile(
        self,
        brand: Brand,
        research: Dict[str, Any],
        competitors: List[Dict[str, str]],
    ):
        """
        Fill missing Brand fields from AI research results.
        Only fills fields that are currently empty — never overwrites user data.
        """
        logger.info("[%s] Step 3: Fill brand profile", brand.name)

        update_fields = []

        # Value proposition
        if not brand.value_proposition:
            differentiators = research.get('key_differentiators', [])
            market_pos = research.get('market_position', '')
            if differentiators or market_pos:
                brand.value_proposition = self._ai._chat(
                    "You are a brand strategist. Write a concise 1-2 sentence value proposition.",
                    f"Brand: {brand.name}\n"
                    f"Category: {brand.specific_category or brand.get_industry_display()}\n"
                    f"Market position: {market_pos}\n"
                    f"Key differentiators: {', '.join(differentiators[:5])}\n"
                    f"Write a clear, concise value proposition (1-2 sentences max).",
                    max_tokens=200,
                )
                update_fields.append('value_proposition')

        # Primary audience
        if not brand.primary_audience:
            buyer_concerns = research.get('buyer_concerns', [])
            if buyer_concerns:
                brand.primary_audience = self._ai._chat(
                    "You are a market researcher. Describe the primary target audience in 1-2 sentences.",
                    f"Brand: {brand.name}\n"
                    f"Category: {brand.specific_category or brand.get_industry_display()}\n"
                    f"Location: {brand.location_display}\n"
                    f"Buyer concerns: {', '.join(buyer_concerns[:6])}\n"
                    f"Products: {', '.join((brand.key_products or [])[:5])}\n"
                    f"Describe the primary target audience in 1-2 sentences.",
                    max_tokens=200,
                )
                update_fields.append('primary_audience')

        # Key products
        if not brand.key_products and research.get('products'):
            brand.key_products = research['products'][:10]
            update_fields.append('key_products')

        # Description
        if not brand.description and research.get('brand_summary'):
            brand.description = research['brand_summary']
            update_fields.append('description')

        if update_fields:
            brand.save(update_fields=update_fields)
            logger.info("[%s] Filled fields: %s", brand.name, update_fields)

    # ═══════════════════════════════════════════════════════════════════════
    #  Step 4: Auto-Create Decision Space + Prompts
    # ═══════════════════════════════════════════════════════════════════════

    def _auto_create_decision_space(
        self,
        brand: Brand,
        research: Dict[str, Any],
        competitors: List[Dict[str, str]],
    ) -> Dict[str, Any]:
        """
        Auto-create a Decision Space with stages, dimensions, and
        AI-generated stratified prompts.
        """
        from app.decisionspace.models import (
            DecisionSpace, DecisionStage, DecisionDimension,
            DecisionPrompt, CompetitorContext,
        )
        logger.info("[%s] Step 4: Auto-create decision space", brand.name)

        # Check if an active decision space already exists
        existing = DecisionSpace.objects.filter(brand=brand, is_active=True).first()
        if existing:
            logger.info("[%s] Active decision space already exists (id=%s)", brand.name, existing.id)
            # Still persist competitors
            self._persist_competitors(existing, competitors)
            return {
                'id': existing.id,
                'version': existing.version,
                'status': 'already_exists',
                'competitors_added': len(competitors),
            }

        specific_category = brand.specific_category or brand.get_industry_display()
        target_market = brand.target_markets[0] if brand.target_markets else 'B2C'

        # ── Create Decision Space ──
        with transaction.atomic():
            space = DecisionSpace.objects.create(
                brand=brand,
                vertical=brand.industry,
                target_market=target_market,
                specific_category=specific_category,
                version=1,
                is_active=True,
                metadata={
                    'auto_created': True,
                    'enrichment_timestamp': timezone.now().isoformat(),
                },
            )

            # ── Create Stages & Dimensions ──
            stages_config = self._generate_stages_and_dimensions(
                brand, specific_category, research
            )

            created_dimensions = []
            for stage_data in stages_config:
                stage = DecisionStage.objects.create(
                    decision_space=space,
                    name=stage_data['name'],
                    order=stage_data['order'],
                    description=stage_data.get('description', ''),
                )
                for dim_data in stage_data['dimensions']:
                    dim = DecisionDimension.objects.create(
                        stage=stage,
                        name=dim_data['name'],
                        weight=dim_data['weight'],
                        description=dim_data.get('description', ''),
                    )
                    created_dimensions.append(dim)

            # ── Persist Competitors ──
            self._persist_competitors(space, competitors)

        # ── Generate Prompts (outside transaction — involves API calls) ──
        prompt_count = self._generate_all_prompts(
            space, brand, research, competitors, created_dimensions
        )

        return {
            'id': space.id,
            'version': space.version,
            'status': 'created',
            'stages': len(stages_config),
            'dimensions': len(created_dimensions),
            'prompts_generated': prompt_count,
            'competitors_added': len(competitors),
        }

    def _persist_competitors(
        self,
        space,
        competitors: List[Dict[str, str]],
    ):
        """Persist discovered competitors to CompetitorContext."""
        from app.decisionspace.models import CompetitorContext
        for comp in competitors:
            CompetitorContext.objects.update_or_create(
                decision_space=space,
                name=comp['name'],
                defaults={
                    'competitor_type': comp.get('type', 'primary'),
                    'metadata': {
                        k: v for k, v in comp.items()
                        if k not in ('name', 'type')
                    },
                },
            )

    def _generate_stages_and_dimensions(
        self,
        brand: Brand,
        specific_category: str,
        research: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        """
        Use AI to generate tailored stages and dimensions for this brand,
        or fall back to sensible defaults.
        """
        buyer_concerns = research.get('buyer_concerns', [])
        products = research.get('products', brand.key_products or [])

        try:
            system = (
                "You are a decision-intelligence architect. Given a brand's context, "
                "design 5 buyer-journey stages with 3-4 dimensions each.\n\n"
                "Return ONLY valid JSON:\n"
                "[\n"
                "  {\n"
                '    "name": "Stage Name",\n'
                '    "order": 1,\n'
                '    "description": "...",\n'
                '    "dimensions": [\n'
                '      {"name": "Dimension Name", "weight": 0.25, "description": "..."}\n'
                "    ]\n"
                "  }\n"
                "]\n\n"
                "Rules:\n"
                "- Stages: Awareness, Consideration, Comparison, Trust/Risk, Conversion\n"
                "- Dimensions should be specific to this brand's category\n"
                "- Weights within a stage must sum to ~1.0\n"
                "- 3-4 dimensions per stage\n"
            )

            user = (
                f"Brand: {brand.name}\n"
                f"Category: {specific_category}\n"
                f"Location: {brand.location_display}\n"
                f"Products: {', '.join(products[:5]) if products else 'N/A'}\n"
                f"Buyer concerns: {', '.join(buyer_concerns[:6]) if buyer_concerns else 'N/A'}\n"
                f"Target market: {brand.target_markets[0] if brand.target_markets else 'B2C'}\n"
                f"Primary audience: {brand.primary_audience or 'General consumers'}\n\n"
                f"Design the buyer-journey stages and dimensions."
            )

            raw = self._ai._chat(system, user, max_tokens=2000)
            stages = self._ai._safe_json(raw)

            if isinstance(stages, list) and len(stages) >= 3:
                # Validate and clean
                cleaned = []
                for s in stages:
                    if not isinstance(s, dict) or 'name' not in s:
                        continue
                    dims = s.get('dimensions', [])
                    if not isinstance(dims, list):
                        continue
                    cleaned_dims = []
                    for d in dims:
                        if isinstance(d, dict) and 'name' in d:
                            weight = d.get('weight', 0.25)
                            if isinstance(weight, (int, float)):
                                weight = min(max(weight, 0.05), 1.0)
                            else:
                                weight = 0.25
                            cleaned_dims.append({
                                'name': d['name'],
                                'weight': weight,
                                'description': d.get('description', ''),
                            })
                    if cleaned_dims:
                        cleaned.append({
                            'name': s['name'],
                            'order': s.get('order', len(cleaned) + 1),
                            'description': s.get('description', ''),
                            'dimensions': cleaned_dims,
                        })
                if len(cleaned) >= 3:
                    return cleaned

        except Exception as exc:
            logger.warning("AI stage generation failed: %s — using defaults", exc)

        # Fallback: default stages
        return self._default_stages(specific_category)

    @staticmethod
    def _default_stages(specific_category: str) -> List[Dict[str, Any]]:
        """Sensible default stages and dimensions."""
        return [
            {
                'name': 'Awareness',
                'order': 1,
                'description': 'How buyers first discover and learn about the category',
                'dimensions': [
                    {'name': 'Category awareness', 'weight': 0.35, 'description': f'Awareness of {specific_category} solutions'},
                    {'name': 'Brand visibility', 'weight': 0.35, 'description': 'How visible the brand is in search/recommendations'},
                    {'name': 'Information quality', 'weight': 0.30, 'description': 'Quality and accessibility of educational content'},
                ],
            },
            {
                'name': 'Consideration',
                'order': 2,
                'description': 'Active evaluation of options',
                'dimensions': [
                    {'name': 'Product capability', 'weight': 0.30, 'description': 'Core product features and capabilities'},
                    {'name': 'Ease of use', 'weight': 0.25, 'description': 'User-friendliness and learning curve'},
                    {'name': 'Pricing perception', 'weight': 0.25, 'description': 'Perceived value for money'},
                    {'name': 'Reviews and social proof', 'weight': 0.20, 'description': 'Peer opinions and third-party validation'},
                ],
            },
            {
                'name': 'Comparison',
                'order': 3,
                'description': 'Side-by-side evaluation against alternatives',
                'dimensions': [
                    {'name': 'Competitive positioning', 'weight': 0.30, 'description': 'How the brand stacks up against competitors'},
                    {'name': 'Feature differentiation', 'weight': 0.25, 'description': 'Unique features vs alternatives'},
                    {'name': 'Accuracy and reliability', 'weight': 0.25, 'description': 'Technical reliability and accuracy'},
                    {'name': 'Value comparison', 'weight': 0.20, 'description': 'Price-to-value ratio vs competitors'},
                ],
            },
            {
                'name': 'Trust / Risk',
                'order': 4,
                'description': 'Building confidence and addressing concerns',
                'dimensions': [
                    {'name': 'Safety and certification', 'weight': 0.30, 'description': 'Regulatory compliance and safety standards'},
                    {'name': 'Brand credibility', 'weight': 0.25, 'description': 'Trust signals, endorsements, credentials'},
                    {'name': 'Customer support', 'weight': 0.25, 'description': 'Post-purchase support and reliability'},
                    {'name': 'Risk mitigation', 'weight': 0.20, 'description': 'Return policies, warranties, guarantees'},
                ],
            },
            {
                'name': 'Conversion / Choice',
                'order': 5,
                'description': 'Final purchase decision',
                'dimensions': [
                    {'name': 'Purchase confidence', 'weight': 0.35, 'description': 'Overall confidence in choosing this brand'},
                    {'name': 'Recommendation likelihood', 'weight': 0.35, 'description': 'Whether AI recommends this brand'},
                    {'name': 'Buying friction', 'weight': 0.30, 'description': 'Ease of purchase process'},
                ],
            },
        ]

    def _generate_all_prompts(
        self,
        space,
        brand: Brand,
        research: Dict[str, Any],
        competitors: List[Dict[str, str]],
        dimensions: list,
    ) -> int:
        """Generate stratified prompts for all dimensions."""
        from app.decisionspace.models import DecisionPrompt

        specific_category = brand.specific_category or brand.get_industry_display()
        target_market = brand.target_markets[0] if brand.target_markets else 'B2C'
        total_created = 0

        for dim in dimensions:
            stage_name = dim.stage.name
            prompt_types = self._get_prompt_type_mix(stage_name)

            for pt_idx, prompt_type in enumerate(prompt_types):
                n_types = len(prompt_types)
                if n_types == 1:
                    can_n, exp_n, str_n = 6, 5, 2
                elif pt_idx == 0:
                    can_n, exp_n, str_n = 4, 3, 1
                else:
                    can_n, exp_n, str_n = 3, 2, 1

                try:
                    stratified = self._ai.generate_stratified_prompts(
                        dimension_name=dim.name,
                        stage_name=stage_name,
                        specific_category=specific_category,
                        brand_name=brand.name,
                        prompt_type=prompt_type,
                        target_market=target_market,
                        brand_context=research,
                        competitors=competitors,
                        dimension_description=dim.description,
                        brand_location=brand.location_display,
                        primary_audience=brand.primary_audience or '',
                        pricing_tier=brand.pricing_tier or '',
                        canonical_count=can_n,
                        exploratory_count=exp_n,
                        stress_count=str_n,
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
                                    'generation_version': 'v4_auto_enrichment',
                                    'had_brand_context': bool(research.get('brand_summary')),
                                    'competitor_count': len(competitors),
                                    'brand_location': brand.location_display,
                                },
                            )
                            total_created += 1

                except Exception as exc:
                    logger.warning(
                        "Prompt generation failed for %s/%s [%s]: %s",
                        stage_name, dim.name, prompt_type, exc,
                    )

        logger.info("[%s] Generated %d prompts total", brand.name, total_created)
        return total_created

    @staticmethod
    def _get_prompt_type_mix(stage_name: str) -> List[str]:
        """Decide prompt_type mix based on buyer journey stage."""
        s = stage_name.lower()
        if 'awareness' in s:
            return ['generic']
        elif 'consideration' in s:
            return ['generic', 'brand_aware']
        elif 'comparison' in s:
            return ['brand_aware', 'brand_specific']
        else:
            return ['brand_aware', 'brand_specific']

