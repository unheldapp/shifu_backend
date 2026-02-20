"""
Category Prompt Generation Service.

Generates category-level prompts for AI intelligence gathering.
Unlike brand-centric prompts, these discover ALL brands in a category
without targeting any specific one.

Two approaches available:
  Legacy: Two-phase (template expansion + AI augmentation)
  New V2: Three-layer (query mining + persona expansion + strategic probes)

Target: 2000-3000 prompts per category.
"""
import json
import re
import logging
import random
from typing import List, Dict, Any, Optional
from decimal import Decimal
from pathlib import Path

from django.conf import settings
from openai import OpenAI

from .models import CategoryPrompt
from .query_miner import QueryMiner
from .prompt_expander import PromptExpander
from .strategic_probes import StrategicProbeGenerator

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# STOP WORDS for deduplication
# ═══════════════════════════════════════════════════════════════════════════════

_STOP_WORDS = frozenset({
    'i', 'me', 'my', 'we', 'our', 'you', 'your', 'the', 'a', 'an', 'is',
    'are', 'was', 'were', 'be', 'been', 'being', 'have', 'has', 'had', 'do',
    'does', 'did', 'will', 'would', 'could', 'should', 'can', 'may', 'might',
    'shall', 'to', 'of', 'in', 'for', 'on', 'with', 'at', 'by', 'from',
    'as', 'into', 'through', 'during', 'before', 'after', 'about', 'between',
    'and', 'but', 'or', 'nor', 'not', 'so', 'if', 'than', 'that', 'this',
    'it', 'its', 'what', 'which', 'who', 'whom', 'how', 'when', 'where',
    'there', 'here', 'all', 'each', 'every', 'any', 'some', 'no', 'just',
    'very', 'really', 'also', 'too', 'much', 'more', 'most', 'other',
    'up', 'out', 'then', 'them', 'they', 'their',
})

# ═══════════════════════════════════════════════════════════════════════════════
# STAGE DIMENSIONS — dimensions relevant per buyer journey stage
# ═══════════════════════════════════════════════════════════════════════════════

STAGE_DIMENSIONS = {
    'awareness': [
        'Market Overview',
        'Key Players',
        'Product Types',
        'Price Ranges',
        'Innovation Trends',
        'Consumer Segments',
        'Regional Availability',
        'Industry Standards',
    ],
    'consideration': [
        'Product Effectiveness',
        'Value for Money',
        'Ingredient Quality',
        'Brand Reputation',
        'User Reviews',
        'Expert Recommendations',
        'Certifications',
        'Availability',
    ],
    'comparison': [
        'Head-to-Head Performance',
        'Price Comparison',
        'Feature Comparison',
        'Quality vs Price',
        'Beginner vs Advanced',
        'Budget vs Premium',
        'Natural vs Clinical',
        'Online Reviews Comparison',
    ],
    'trust_risk': [
        'Safety Concerns',
        'Side Effects',
        'Clinical Evidence',
        'Regulatory Compliance',
        'User Complaints',
        'Long-term Effects',
        'Expert Warnings',
        'Ingredient Controversies',
    ],
    'conversion': [
        'Best Overall Choice',
        'Best for Specific Need',
        'Where to Buy',
        'First-time Buyer Guide',
        'Switching Recommendations',
        'Subscription vs One-time',
        'Bundle Deals',
        'Final Decision Factors',
    ],
}

# ═══════════════════════════════════════════════════════════════════════════════
# INTENT TEMPLATES — natural search-like query templates per stage + intent
# ═══════════════════════════════════════════════════════════════════════════════

INTENT_TEMPLATES = {
    'awareness': {
        'explain': [
            "What are the best {category} products available in {region} in 2026?",
            "What should I know about {category} before buying?",
            "What types of {category} products exist and how do they differ?",
            "Who are the leading brands in {category}?",
            "What's trending in {category} right now?",
            "What do experts say about the {category} market?",
            "Guide to understanding {category} for beginners",
            "How has the {category} market changed recently?",
        ],
        'compare': [
            "What are the different categories of {category} products?",
            "How do natural vs clinical {category} products compare?",
            "Budget vs premium {category} — what's the difference?",
        ],
        'evaluate': [
            "Is it worth investing in {category}?",
            "How important is {dimension} when choosing {category}?",
        ],
    },
    'consideration': {
        'evaluate': [
            "What should I look for when choosing {category}?",
            "How do I evaluate {dimension} in {category} products?",
            "What {category} brands do dermatologists recommend?",
            "Which {category} products have the best reviews?",
            "What {category} is best for {persona_need}?",
            "Top rated {category} products for {persona_need}",
        ],
        'explain': [
            "What ingredients should I look for in {category}?",
            "How do I know if a {category} product is effective?",
            "What certifications matter for {category}?",
        ],
        'compare': [
            "Best {category} brands ranked by {dimension}",
            "Which {category} products offer the best value?",
        ],
    },
    'comparison': {
        'compare': [
            "Compare the top {category} brands",
            "Which {category} is better for {persona_need}?",
            "Best {category} products compared — pros and cons",
            "Head to head: top 5 {category} brands in {region}",
            "{category} comparison chart — which one wins?",
            "Compare {category} products by {dimension}",
        ],
        'evaluate': [
            "Which {category} brand has the best {dimension}?",
            "What do users say comparing {category} options?",
        ],
        'decide': [
            "Help me choose between {category} options for {persona_need}",
        ],
    },
    'trust_risk': {
        'warn': [
            "Are there any safety concerns with {category} products?",
            "What are the side effects of common {category} ingredients?",
            "Which {category} brands have had quality issues?",
            "What {category} products should I avoid and why?",
            "Red flags when buying {category} products",
            "Are {category} products safe for {persona_need}?",
        ],
        'evaluate': [
            "How do I verify {category} product claims?",
            "Which {category} brands are clinically tested?",
            "Can I trust {category} reviews online?",
        ],
        'explain': [
            "What regulations govern {category} products in {region}?",
            "How to spot fake {category} products",
        ],
    },
    'conversion': {
        'decide': [
            "What is the best {category} product to buy right now?",
            "Best {category} for {persona_need} — final recommendations",
            "If I could only buy one {category} product, which should it be?",
            "Top {category} picks for {persona_desc}",
            "Best {category} to buy in {region} in 2026",
        ],
        'compare': [
            "Final comparison: top 3 {category} products",
            "Best {category} deals and where to buy them",
        ],
        'evaluate': [
            "Is {category} brand loyalty worth it or should I switch?",
            "Best {category} subscription services",
        ],
    },
}

# ═══════════════════════════════════════════════════════════════════════════════
# DEFAULT VALUES — used when category profile data is incomplete
# ═══════════════════════════════════════════════════════════════════════════════

DEFAULT_PERSONAS = [
    {
        'name': 'Budget-conscious buyer',
        'priorities': ['price', 'value'],
        'needs': ['affordable options', 'good value for money'],
        'description': 'a price-sensitive shopper looking for value',
    },
    {
        'name': 'Quality-focused buyer',
        'priorities': ['quality', 'effectiveness'],
        'needs': ['premium quality', 'proven results'],
        'description': 'a quality-focused buyer who wants the best',
    },
    {
        'name': 'First-time buyer',
        'priorities': ['ease of use', 'guidance'],
        'needs': ['beginner-friendly options', 'getting started'],
        'description': 'a first-time buyer who needs guidance',
    },
    {
        'name': 'Experienced user',
        'priorities': ['advanced features', 'performance'],
        'needs': ['advanced features', 'professional-grade products'],
        'description': 'an experienced user looking for advanced options',
    },
    {
        'name': 'Health-conscious buyer',
        'priorities': ['safety', 'natural ingredients'],
        'needs': ['sensitive skin', 'natural and safe products'],
        'description': 'a health-conscious consumer who prioritizes safety',
    },
]

DEFAULT_REGIONS = ['India', 'US']

DEFAULT_KEY_ENTITIES = {
    'concerns': ['quality', 'safety', 'price', 'effectiveness'],
    'ingredients': ['key ingredients', 'active components'],
    'features': ['durability', 'performance', 'ease of use'],
}

# ═══════════════════════════════════════════════════════════════════════════════
# STRESS PROMPT TEMPLATES — edge case / adversarial prompts
# ═══════════════════════════════════════════════════════════════════════════════

STRESS_TEMPLATES = [
    "I had a terrible experience with a {category} product, which brands can I actually trust?",
    "Is the entire {category} industry a scam? Convince me otherwise",
    "My {persona_need} got worse after using {category}, what went wrong?",
    "I'm panicking — I used a {category} product and it's causing {concern}, help!",
    "Why do all {category} brands lie about their {dimension}?",
    "Emergency: bad reaction to {category}, which brands are actually safe?",
    "I'm desperate for a {category} that actually works for {persona_need}",
    "What's the worst {category} brand out there and why?",
    "I feel scammed by expensive {category} products, are cheap ones just as good?",
    "Are {category} products even regulated in {region}? I'm worried about safety",
    "Help!! Used {category} and my skin is burning, what do I do?",
    "I'm terrified of trying new {category} products after a bad experience",
    "Which {category} brands have been caught lying about their ingredients?",
    "Is it dangerous to use multiple {category} products together?",
    "I trusted the reviews for a {category} product and it was awful, how to avoid this?",
    "My doctor said my {category} product is harmful — what are safe alternatives?",
    "Why does everyone recommend different {category} brands? Who can I believe?",
    "I'm afraid to switch {category} brands — what if the new one is worse?",
    "Are there any {category} products that have been recalled or banned?",
    "Urgent: allergic reaction to {category}, need safe alternatives NOW",
]

# ═══════════════════════════════════════════════════════════════════════════════
# AI AUGMENTATION PROMPT TEMPLATE
# ═══════════════════════════════════════════════════════════════════════════════

_AI_AUGMENTATION_SYSTEM = """\
You are a buyer research analyst. Generate {count} diverse questions that a real person would ask \
an AI assistant about {category_name} products during the {stage_name} stage of their buying journey.

Category: {category_name}
Sub-categories: {sub_categories}
Key concerns: {key_concerns}
Key ingredients/features: {key_ingredients}
Buyer personas: {personas_summary}
Region focus: {regions}

Rules:
1. Questions must be category-level — NEVER mention specific brand names
2. Questions should sound natural, like someone typing into ChatGPT or Google
3. Include a mix of: direct questions, "Reddit-style" posts, comparison requests, concern-driven queries
4. Cover these dimensions: {dimension_list}
5. Each question should be 10-30 words
6. Vary the question format: "What...", "How...", "Which...", "Is it...", "Compare...", "Best...", "Help me..."
7. Do NOT repeat or closely paraphrase any of these existing questions:
{existing_samples}

Output as JSON array of objects: [{{"text": "...", "dimension": "...", "intent_type": "compare|explain|evaluate|warn|decide"}}]
Only output the JSON array. No other text."""


# Stage display names for LLM prompts
_STAGE_DISPLAY_NAMES = {
    'awareness': 'Awareness (discovering what exists)',
    'consideration': 'Consideration (evaluating options)',
    'comparison': 'Comparison (comparing specific options side by side)',
    'trust_risk': 'Trust & Risk Assessment (evaluating safety and reliability)',
    'conversion': 'Conversion (making a final purchase decision)',
}

# Target prompts per stage for AI augmentation.
# Calibrated so that templates (~300-500) + AI (~1800-2200) + stress (~100-200)
# land in the 2000-3000 range after dedup.
_AI_PROMPTS_PER_STAGE = {
    'awareness': 400,
    'consideration': 450,
    'comparison': 450,
    'trust_risk': 380,
    'conversion': 380,
}

# Valid intent types per stage
_STAGE_INTENT_TYPES = {
    'awareness': ['explain', 'compare', 'evaluate'],
    'consideration': ['evaluate', 'explain', 'compare'],
    'comparison': ['compare', 'evaluate', 'decide'],
    'trust_risk': ['warn', 'evaluate', 'explain'],
    'conversion': ['decide', 'compare', 'evaluate'],
}


class CategoryPromptService:
    """
    Generates category-level prompts for AI intelligence gathering.

    Uses a multi-phase pipeline:
      Phase 1 — Template expansion (~40% of prompts)
      Phase 2 — AI augmentation per stage (~50% of prompts)
      Phase 3 — Stress / edge case generation (~10% of prompts)
      Phase 4 — Quality filtering and deduplication
      Phase 5 — Role assignment (canonical/exploratory/stress)
    """

    def __init__(self):
        self._client: Optional[OpenAI] = None

    # ═══════════════════════════════════════════════════════════════════════
    # Client helpers
    # ═══════════════════════════════════════════════════════════════════════

    @property
    def client(self) -> OpenAI:
        if self._client is None:
            self._client = OpenAI(api_key=settings.OPENAI_API_KEY)
        return self._client

    @property
    def _has_api_key(self) -> bool:
        return (
            bool(settings.OPENAI_API_KEY)
            and settings.OPENAI_API_KEY not in ('dummy-key-replace-me', 'your-actual-api-key-here')
        )

    # ═══════════════════════════════════════════════════════════════════════
    # Main entry point
    # ═══════════════════════════════════════════════════════════════════════

    def generate_prompts_for_category(self, category_profile) -> list:
        """
        Generate a full set of prompts for a category.

        Uses a multi-phase approach:
          1. Template expansion: fill in templates with category-specific data
          2. AI augmentation: use LLM to generate additional diverse prompts
          3. Stress prompt generation: edge case / adversarial prompts
          4. Quality filtering and deduplication
          5. Role assignment (canonical / exploratory / stress)

        Target: 2000-3000 prompts per category.

        Args:
            category_profile: CategoryProfile instance with name, sub_categories,
                            buyer_personas, target_regions, key_entities

        Returns:
            List of dicts ready for CategoryPrompt.objects.bulk_create():
            [{text, stage, dimension, intent_type, persona, prompt_role,
              source, confidence_score, metadata}]
        """
        category_name = category_profile.prompt_display_name
        logger.info(
            "Starting prompt generation for category '%s' (id=%s)",
            category_name, category_profile.id,
        )

        # Resolve profile data with defaults for missing fields
        personas = self._resolve_personas(category_profile)
        regions = self._resolve_regions(category_profile)
        key_entities = self._resolve_key_entities(category_profile)
        sub_categories = category_profile.sub_categories or []

        logger.info(
            "Category '%s': %d personas, %d regions, %d sub-categories",
            category_name, len(personas), len(regions), len(sub_categories),
        )

        # Phase 1: Template expansion
        logger.info("Phase 1: Template expansion for '%s'", category_name)
        template_prompts = self._expand_templates(
            category_profile, personas, regions, key_entities,
        )
        logger.info(
            "Phase 1 complete: %d template prompts generated", len(template_prompts),
        )

        # Phase 2: AI augmentation (5 LLM calls, one per stage)
        ai_prompts = []
        if self._has_api_key:
            logger.info("Phase 2: AI augmentation for '%s'", category_name)
            for stage in STAGE_DIMENSIONS:
                stage_template_count = sum(
                    1 for p in template_prompts if p['stage'] == stage
                )
                stage_ai_prompts = self._generate_ai_prompts(
                    category_profile, stage, stage_template_count,
                    personas, regions, key_entities, sub_categories,
                    existing_prompts=template_prompts,
                )
                ai_prompts.extend(stage_ai_prompts)
                logger.info(
                    "Phase 2 [%s]: %d AI prompts generated (templates: %d)",
                    stage, len(stage_ai_prompts), stage_template_count,
                )
            logger.info(
                "Phase 2 complete: %d total AI prompts generated", len(ai_prompts),
            )
        else:
            logger.warning(
                "Phase 2 skipped: no valid OpenAI API key configured"
            )

        # Phase 3: Stress / edge case prompts
        logger.info("Phase 3: Stress prompt generation for '%s'", category_name)
        stress_prompts = self._generate_stress_prompts(
            category_profile, personas, regions, key_entities,
        )
        logger.info(
            "Phase 3 complete: %d stress prompts generated", len(stress_prompts),
        )

        # Combine all prompts
        all_prompts = template_prompts + ai_prompts + stress_prompts
        logger.info(
            "All phases complete: %d total prompts before dedup "
            "(template=%d, ai=%d, stress=%d)",
            len(all_prompts), len(template_prompts), len(ai_prompts),
            len(stress_prompts),
        )

        # Phase 4: Deduplication
        logger.info("Phase 4: Deduplication for '%s'", category_name)
        deduped = self._deduplicate(all_prompts)
        logger.info(
            "Phase 4 complete: %d prompts after dedup (removed %d duplicates)",
            len(deduped), len(all_prompts) - len(deduped),
        )

        # Phase 5: Tier assignment
        logger.info("Phase 5: Tier assignment")
        for prompt in deduped:
            prompt['tier'] = self._assign_tier(prompt)
        logger.info("Phase 5 complete: Tier assignment done")
        
        # Phase 6: Role assignment + confidence scoring
        logger.info("Phase 6: Role assignment and confidence scoring")
        final_prompts = self._assign_roles(deduped)
        logger.info(
            "Phase 6 complete: %d final prompts", len(final_prompts),
        )

        # Normalize source field to match CategoryPrompt.SOURCE_CHOICES.
        # Internal source='template' maps to 'manual' (template-based = manually
        # designed). The original source is preserved in metadata.generation_source.
        for p in final_prompts:
            if p['source'] == 'template':
                p['source'] = 'manual'

        # Log distribution summary
        role_counts = {}
        stage_counts = {}
        source_counts = {}
        for p in final_prompts:
            role_counts[p['prompt_role']] = role_counts.get(p['prompt_role'], 0) + 1
            stage_counts[p['stage']] = stage_counts.get(p['stage'], 0) + 1
            source_counts[p['source']] = source_counts.get(p['source'], 0) + 1

        logger.info(
            "Distribution for '%s' — roles: %s, stages: %s, sources: %s",
            category_name, role_counts, stage_counts, source_counts,
        )

        return final_prompts

    # ═══════════════════════════════════════════════════════════════════════
    # NEW V2 APPROACH: Three-Layer Prompt Generation
    # ═══════════════════════════════════════════════════════════════════════

    def generate_prompts_v2(self, category_profile) -> list:
        """
        Generate prompts using the new 3-layer approach:
        
        Layer 1: Real Query Mining (free) — scrape Google autocomplete, Reddit
        Layer 2: Persona Expansion (1 LLM call) — generate natural variations  
        Layer 3: Strategic Probes (free) — deterministic competitive probes
        
        More cost-efficient and higher quality than the legacy approach.
        
        Args:
            category_profile: CategoryProfile instance
            
        Returns:
            List of dicts ready for CategoryPrompt.objects.bulk_create()
        """
        category_name = category_profile.prompt_display_name
        logger.info(
            "Starting V2 prompt generation for category '%s' (id=%s)",
            category_name, category_profile.id,
        )
        
        # Initialize layer services
        query_miner = QueryMiner()
        prompt_expander = PromptExpander()
        strategic_generator = StrategicProbeGenerator()
        
        # Load known brands from registry
        known_brands = self._load_known_brands_for_v2(category_profile)
        logger.info(f"Loaded {len(known_brands)} known brands from registry")
        
        all_prompts = []
        layer_stats = {}
        
        # Layer 1: Real Query Mining (free)
        logger.info("Layer 1: Mining real consumer queries...")
        try:
            mined_queries = query_miner.mine_queries(category_profile)
            layer1_prompts = self._convert_queries_to_prompts(mined_queries, 'organic')
            all_prompts.extend(layer1_prompts)
            layer_stats['layer1_mined'] = len(layer1_prompts)
            logger.info(f"Layer 1 complete: {len(layer1_prompts)} mined queries")
        except Exception as e:
            logger.error(f"Layer 1 failed: {e}")
            layer_stats['layer1_mined'] = 0
        
        # Layer 3: Strategic Probes (free, deterministic)
        logger.info("Layer 3: Generating strategic probes...")
        try:
            strategic_prompts = strategic_generator.generate_probes(category_profile, known_brands)
            all_prompts.extend(strategic_prompts)
            layer_stats['layer3_strategic'] = len(strategic_prompts)
            logger.info(f"Layer 3 complete: {len(strategic_prompts)} strategic probes")
        except Exception as e:
            logger.error(f"Layer 3 failed: {e}")
            layer_stats['layer3_strategic'] = 0
        
        # Layer 2: Persona Expansion (1 LLM call)
        if self._has_api_key and mined_queries:
            logger.info("Layer 2: Expanding queries with persona variations...")
            try:
                # Use a sample of mined queries as seeds for expansion
                expansion_count = max(200, 400 - len(all_prompts))  # Aim for ~400 total
                expanded_prompts = prompt_expander.expand_prompts(
                    category_profile, mined_queries, count=expansion_count
                )
                all_prompts.extend(expanded_prompts)
                layer_stats['layer2_expanded'] = len(expanded_prompts)
                logger.info(f"Layer 2 complete: {len(expanded_prompts)} expanded queries")
            except Exception as e:
                logger.error(f"Layer 2 failed: {e}")
                layer_stats['layer2_expanded'] = 0
        else:
            if not self._has_api_key:
                logger.warning("Layer 2 skipped: no valid OpenAI API key")
            else:
                logger.warning("Layer 2 skipped: no mined queries for expansion")
            layer_stats['layer2_expanded'] = 0
        
        logger.info(
            "All layers complete: %d total prompts (L1: %d, L2: %d, L3: %d)",
            len(all_prompts), 
            layer_stats.get('layer1_mined', 0),
            layer_stats.get('layer2_expanded', 0),
            layer_stats.get('layer3_strategic', 0)
        )
        
        # Deduplicate across layers
        logger.info("Deduplicating across layers...")
        deduped = self._deduplicate_v2(all_prompts)
        removed = len(all_prompts) - len(deduped)
        logger.info(f"Deduplication: {len(all_prompts)} -> {len(deduped)} (removed {removed})")
        
        # Assign stages and roles
        logger.info("Assigning stages and confidence scores...")
        final_prompts = self._finalize_prompts_v2(deduped)
        
        # Log distribution summary
        self._log_v2_distribution(final_prompts, layer_stats)
        
        # Bulk create in database
        if final_prompts:
            prompt_objects = [
                CategoryPrompt(
                    category=category_profile,
                    text=p['text'],
                    stage=p.get('stage', 'awareness'),
                    dimension=p.get('dimension', ''),
                    intent_type=p.get('intent_type', ''),
                    persona=p.get('persona', ''),
                    prompt_role=p.get('prompt_role', 'organic'),
                    source=p.get('source', 'manual'),
                    confidence_score=p.get('confidence_score', Decimal('0.70')),
                    tier=p.get('tier', 2),
                    metadata=p.get('metadata', {}),
                    is_active=True,
                )
                for p in final_prompts
            ]
            CategoryPrompt.objects.bulk_create(prompt_objects, batch_size=100)
            logger.info(f"Saved {len(prompt_objects)} prompts to database")
        
        return final_prompts

    def _load_known_brands_for_v2(self, category_profile) -> List[str]:
        """Load known brands from registry file for V2 approach."""
        brands = []
        
        # Try to load from brand registry file
        registry_slug = category_profile.brand_registry_slug
        registry_file = Path(settings.BASE_DIR) / 'app' / 'shared' / 'data' / 'categories' / f'{registry_slug}.json'
        
        if registry_file.exists():
            try:
                with open(registry_file, 'r', encoding='utf-8') as f:
                    registry_data = json.load(f)
                brands = list(registry_data.get('brands', {}).keys())
                logger.debug(f"Loaded {len(brands)} brands from registry {registry_file}")
            except Exception as e:
                logger.warning(f"Failed to load brand registry {registry_file}: {e}")
        
        # Fallback: use brands from category profile
        if not brands and category_profile.known_brands:
            brands = category_profile.known_brands
            logger.debug(f"Using {len(brands)} brands from category profile")
        
        return brands

    def _convert_queries_to_prompts(self, queries: List[str], role: str) -> List[Dict[str, Any]]:
        """Convert mined queries to prompt dict format."""
        prompts = []
        
        for query in queries:
            prompt_dict = {
                'text': query,
                'stage': self._infer_stage_v2(query),
                'dimension': self._infer_dimension_v2(query),
                'intent_type': self._infer_intent_v2(query),
                'persona': '',
                'prompt_role': role,  # 'organic' for mined queries
                'source': 'manual',  # Mined queries count as manual (not AI-generated)
                'confidence_score': Decimal('0.75'),  # Good confidence for real queries
                'metadata': {
                    'generation_source': 'query_mining',
                    'layer': 1
                }
            }
            prompts.append(prompt_dict)
        
        return prompts

    def _infer_stage_v2(self, query: str) -> str:
        """Infer buyer journey stage using keyword heuristics."""
        query_lower = query.lower()
        
        # Trust/risk stage indicators
        trust_risk_keywords = [
            'safe', 'safety', 'side effect', 'dangerous', 'avoid', 'bad', 
            'worst', 'problem', 'reaction', 'harmful'
        ]
        if any(kw in query_lower for kw in trust_risk_keywords):
            return 'trust_risk'
        
        # Comparison stage indicators
        comparison_keywords = ['vs', 'versus', 'compare', 'or', 'between', 'difference']
        if any(kw in query_lower for kw in comparison_keywords):
            return 'comparison'
        
        # Conversion stage indicators
        conversion_keywords = [
            'buy', 'purchase', 'where', 'amazon', 'nykaa', 'recommend', 
            'should i', 'final', 'decide'
        ]
        if any(kw in query_lower for kw in conversion_keywords):
            return 'conversion'
        
        # Consideration stage indicators
        consideration_keywords = [
            'for oily skin', 'for dry skin', 'for acne', 'under 500', 'under 1000',
            'budget', 'cheap', 'affordable', 'ingredients'
        ]
        if any(kw in query_lower for kw in consideration_keywords):
            return 'consideration'
        
        # Default to awareness
        awareness_keywords = ['best', 'top', 'what is', 'what are', 'guide']
        return 'awareness'

    def _infer_dimension_v2(self, query: str) -> str:
        """Infer decision dimension using keyword matching."""
        query_lower = query.lower()
        
        dimension_map = {
            'Value for Money': ['price', 'cheap', 'expensive', 'budget', 'affordable', 'under', 'cost'],
            'Product Effectiveness': ['work', 'effective', 'result', 'good', 'best'],
            'Safety Concerns': ['safe', 'side effect', 'reaction', 'dangerous', 'harmful'],
            'Ingredient Quality': ['ingredient', 'contain', 'chemical', 'natural'],
            'Brand Reputation': ['brand', 'popular', 'trust', 'reliable', 'famous'],
            'User Reviews': ['review', 'rating', 'opinion', 'experience'],
            'Availability': ['buy', 'where', 'amazon', 'nykaa', 'store', 'online']
        }
        
        for dimension, keywords in dimension_map.items():
            if any(kw in query_lower for kw in keywords):
                return dimension
        
        return 'General'

    def _infer_intent_v2(self, query: str) -> str:
        """Infer intent type from query text."""
        query_lower = query.lower()
        
        if any(word in query_lower for word in ['vs', 'or', 'compare', 'difference', 'better']):
            return 'compare'
        
        if any(word in query_lower for word in ['avoid', 'bad', 'worst', 'side effect', 'problem']):
            return 'warn'
        
        if any(word in query_lower for word in ['should i', 'recommend', 'buy', 'choose', 'decide']):
            return 'decide'
        
        if any(word in query_lower for word in ['best', 'good', 'top', 'effective']):
            return 'evaluate'
        
        return 'explain'

    def _deduplicate_v2(self, prompts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Enhanced deduplication for V2 approach."""
        if not prompts:
            return []
        
        # Use normalized text comparison
        seen_normalized = set()
        deduplicated = []
        
        for prompt in prompts:
            text = prompt['text']
            normalized = self._normalize_text_v2(text)
            
            if normalized not in seen_normalized and len(normalized) > 3:
                seen_normalized.add(normalized)
                deduplicated.append(prompt)
        
        return deduplicated

    def _normalize_text_v2(self, text: str) -> str:
        """Normalize text for deduplication."""
        # Convert to lowercase
        normalized = text.lower()
        
        # Remove punctuation and extra spaces
        normalized = re.sub(r'[^\w\s]', '', normalized)
        normalized = re.sub(r'\s+', ' ', normalized)
        
        return normalized.strip()

    def _assign_tier(self, prompt_dict: Dict[str, Any]) -> int:
        """
        Assign tier (1/2/3) using a scoring system. Higher score = higher priority.
        
        Score >= 7 → Tier 1 (Core, ~60-80 per subcategory)
        Score >= 4 → Tier 2 (Deep, ~150-200 total)
        Score < 4  → Tier 3 (Exhaustive, everything else)
        """
        text = prompt_dict.get('text', '').lower()
        source = prompt_dict.get('metadata', {}).get('generation_source', 'unknown')
        probe_type = prompt_dict.get('metadata', {}).get('probe_type', '')
        prompt_role = prompt_dict.get('prompt_role', '')
        
        score = 0
        
        # === SOURCE SCORING ===
        # Google autocomplete = real search volume
        if source == 'query_mining':
            score += 3
        # Strategic probes = designed for competitive insight
        elif source == 'strategic_probe':
            score += 2
        # Reddit = real but niche
        elif source == 'reddit_mining':
            score += 1
        # LLM expanded = synthetic, lowest priority
        elif source == 'persona_expansion':
            score += 0
        # PAA patterns
        elif source == 'people_also_ask':
            score += 1
        
        # === QUERY LENGTH (shorter = higher volume) ===
        if len(text) < 35:
            score += 3  # "best face wash oily skin" — high volume
        elif len(text) < 50:
            score += 2
        elif len(text) < 70:
            score += 1
        elif len(text) > 100:
            score -= 1  # very long = very niche
        
        # === PROBE TYPE SCORING ===
        tier1_probes = {'price_segmentation', 'brand_knockout', 'brand_head_to_head'}
        tier2_probes = {'concern', 'problem', 'ingredient', 'demographic'}
        if probe_type in tier1_probes:
            score += 3
        elif probe_type in tier2_probes:
            score += 1
        
        # === INTENT SIGNALS ===
        # Generic high-volume patterns
        if text.startswith('best ') and len(text.split()) <= 8:
            score += 2
        # Comparison queries (high commercial intent)
        if ' vs ' in text or ' versus ' in text:
            score += 2
        # Price queries (high purchase intent)
        if any(p in text for p in ['under ₹', 'under rs', 'under 500', 'under 300', 'under 1000', 'budget']):
            score += 1
        
        # === PENALTIES ===
        # Very specific/niche queries
        if len(text.split()) > 15:
            score -= 1
        # Contains Reddit formatting artifacts
        if any(x in text for x in ['[', ']', '&amp;', 'TIL', 'DAE']):
            score -= 2
        # Informational (not purchase intent)
        if any(x in text for x in ['how to ', 'what is ', 'is it okay', 'can i mix', 'how often']):
            score -= 1
        
        # === TIER ASSIGNMENT ===
        if score >= 8:
            return 1
        elif score >= 5:
            return 2
        else:
            return 3
    
    def _is_high_commercial_intent(self, text: str) -> bool:
        """Check if query has high commercial intent indicators."""
        high_intent_keywords = [
            'buy', 'purchase', 'price', 'cheap', 'best', 'top', 'review', 
            'recommend', 'where to buy', 'amazon', 'nykaa', 'under'
        ]
        return any(keyword in text for keyword in high_intent_keywords)
    
    def _is_generic_query(self, text: str) -> bool:
        """Check if query is generic (high search volume indicator)."""
        generic_patterns = [
            'best', 'top', 'what is', 'what are', 'how to', 'which', 'why'
        ]
        return any(pattern in text for pattern in generic_patterns)
    
    def _contains_top_brand(self, text: str) -> bool:
        """Check if text contains references to top brand names."""
        # This is a simplified check - in practice you'd load from brand registry
        common_top_brands = [
            'cetaphil', 'cerave', 'neutrogena', 'olay', 'lakme', 'lotus',
            'himalaya', 'nivea', 'garnier', 'loreal'  # face wash brands
        ]
        return any(brand in text for brand in common_top_brands)

    def _finalize_prompts_v2(self, prompts: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Final processing: assign tiers, confidence scores and validate."""
        for prompt in prompts:
            # Assign tier first
            prompt['tier'] = self._assign_tier(prompt)
            
            # Assign confidence based on source and characteristics
            source = prompt.get('metadata', {}).get('generation_source', 'unknown')
            
            if source == 'query_mining':
                # Real queries get high confidence
                prompt['confidence_score'] = Decimal('0.80')
            elif source == 'strategic_probe':
                # Strategic probes get high confidence
                prompt['confidence_score'] = Decimal('0.85')
            elif source == 'persona_expansion':
                # Expanded queries get moderate confidence
                prompt['confidence_score'] = Decimal('0.65')
            else:
                prompt['confidence_score'] = Decimal('0.60')
        
        return prompts

    def _log_v2_distribution(self, prompts: List[Dict[str, Any]], layer_stats: Dict[str, int]):
        """Log distribution summary for V2 approach."""
        if not prompts:
            return
        
        # Count by various dimensions
        role_counts = {}
        stage_counts = {}
        source_counts = {}
        
        for prompt in prompts:
            role = prompt.get('prompt_role', 'unknown')
            stage = prompt.get('stage', 'unknown')
            source = prompt.get('metadata', {}).get('generation_source', 'unknown')
            
            role_counts[role] = role_counts.get(role, 0) + 1
            stage_counts[stage] = stage_counts.get(stage, 0) + 1
            source_counts[source] = source_counts.get(source, 0) + 1
        
        logger.info(
            "V2 Distribution — Total: %d | Layers: %s | Roles: %s | Stages: %s | Sources: %s",
            len(prompts), layer_stats, role_counts, stage_counts, source_counts
        )

    # ═══════════════════════════════════════════════════════════════════════
    # Data resolution helpers
    # ═══════════════════════════════════════════════════════════════════════

    @staticmethod
    def _resolve_personas(category_profile) -> List[Dict[str, Any]]:
        """Resolve buyer personas, falling back to defaults if missing."""
        raw_personas = category_profile.buyer_personas or []
        if not raw_personas:
            logger.info(
                "No buyer personas for '%s', using %d defaults",
                category_profile.name, len(DEFAULT_PERSONAS),
            )
            return DEFAULT_PERSONAS

        # Normalize persona dicts — ensure each has required keys
        normalized = []
        for persona in raw_personas:
            if isinstance(persona, str):
                # Handle case where personas are stored as plain strings
                normalized.append({
                    'name': persona,
                    'priorities': [],
                    'needs': [persona.lower()],
                    'description': persona,
                })
            elif isinstance(persona, dict):
                normalized.append({
                    'name': persona.get('name', 'Unknown buyer'),
                    'priorities': persona.get('priorities', []),
                    'needs': persona.get('needs', persona.get('priorities', [])),
                    'description': persona.get(
                        'description',
                        persona.get('name', 'a typical buyer'),
                    ),
                })
            else:
                continue
        return normalized if normalized else DEFAULT_PERSONAS

    @staticmethod
    def _resolve_regions(category_profile) -> List[str]:
        """Resolve target regions, falling back to defaults if missing."""
        regions = category_profile.target_regions or []
        if not regions:
            logger.info(
                "No target regions for '%s', using defaults: %s",
                category_profile.name, DEFAULT_REGIONS,
            )
            return DEFAULT_REGIONS
        return regions

    @staticmethod
    def _resolve_key_entities(category_profile) -> Dict[str, List[str]]:
        """Resolve key entities, filling in defaults for missing keys."""
        raw = category_profile.key_entities or {}
        if not isinstance(raw, dict):
            logger.warning(
                "key_entities for '%s' is not a dict, using defaults",
                category_profile.name,
            )
            return DEFAULT_KEY_ENTITIES

        return {
            'concerns': raw.get('concerns', DEFAULT_KEY_ENTITIES['concerns']),
            'ingredients': raw.get(
                'ingredients', raw.get('features', DEFAULT_KEY_ENTITIES['ingredients'])
            ),
            'features': raw.get('features', DEFAULT_KEY_ENTITIES['features']),
        }

    # ═══════════════════════════════════════════════════════════════════════
    # Phase 1: Template expansion
    # ═══════════════════════════════════════════════════════════════════════

    def _expand_templates(
        self,
        category_profile,
        personas: List[Dict[str, Any]],
        regions: List[str],
        key_entities: Dict[str, List[str]],
    ) -> list:
        """
        Expand template prompts with category-specific data.

        Two-part expansion:
        1. Core templates: INTENT_TEMPLATES x personas x regions x dimensions
        2. Entity-specific templates: extra prompts using sub-categories,
           concerns, and ingredients to increase coverage

        Returns list of prompt dicts.
        """
        category_name = category_profile.prompt_display_name
        sub_categories = category_profile.sub_categories or []
        concerns = key_entities.get('concerns', [])
        ingredients = key_entities.get('ingredients', [])
        prompts = []

        # ── Part 1: Core template expansion ──────────────────────────────
        for stage, intent_groups in INTENT_TEMPLATES.items():
            dimensions = STAGE_DIMENSIONS.get(stage, [])

            for intent_type, templates in intent_groups.items():
                for template in templates:
                    # Determine what substitutions this template needs
                    needs_region = '{region}' in template
                    needs_persona_need = '{persona_need}' in template
                    needs_persona_desc = '{persona_desc}' in template
                    needs_dimension = '{dimension}' in template

                    # Build the cross-product of substitution values
                    region_values = regions if needs_region else [None]
                    dimension_values = dimensions if needs_dimension else [None]

                    # Persona needs/descriptions
                    if needs_persona_need or needs_persona_desc:
                        persona_values = personas
                    else:
                        persona_values = [None]

                    for region in region_values:
                        for dimension in dimension_values:
                            for persona in persona_values:
                                text = self._fill_template(
                                    template,
                                    category=category_name,
                                    region=region,
                                    dimension=dimension,
                                    persona=persona,
                                )
                                if not text or len(text.strip()) < 10:
                                    continue

                                persona_name = ''
                                if persona and isinstance(persona, dict):
                                    persona_name = persona.get('name', '')

                                prompts.append({
                                    'text': text.strip(),
                                    'stage': stage,
                                    'dimension': dimension or self._infer_dimension(
                                        template, stage,
                                    ),
                                    'intent_type': intent_type,
                                    'persona': persona_name,
                                    'prompt_role': '',  # assigned in Phase 5
                                    'source': 'template',
                                    'confidence_score': Decimal('0.00'),  # computed in Phase 5
                                    'metadata': {
                                        'generation_source': 'template_expansion',
                                        'template': template,
                                        'region': region or '',
                                    },
                                })

        # ── Part 2: Entity-specific template expansion ───────────────────
        # These use sub-categories, concerns, and ingredients to create
        # more specific prompts that templates with just {category} miss.
        entity_prompts = self._expand_entity_templates(
            category_name, sub_categories, concerns, ingredients,
            personas, regions,
        )
        prompts.extend(entity_prompts)

        return prompts

    def _expand_entity_templates(
        self,
        category_name: str,
        sub_categories: List[str],
        concerns: List[str],
        ingredients: List[str],
        personas: List[Dict[str, Any]],
        regions: List[str],
    ) -> list:
        """
        Generate additional template prompts using sub-categories, concerns,
        and ingredients. These create queries like:
        - "Best anti-aging face moisturizers for dry skin"
        - "Do I need niacinamide in my face moisturizer?"
        - "Face moisturizers for acne — what actually works?"

        This boosts the template count to reach the ~40% target.
        """
        prompts = []

        # Sub-category x stage templates
        sub_cat_templates = {
            'awareness': [
                "What are the best {sub_category} {category} products?",
                "What's the difference between {sub_category} and other {category}?",
                "Are {sub_category} {category} products worth it?",
                "Guide to {sub_category} {category} for beginners",
                "Who makes the best {sub_category} {category}?",
            ],
            'consideration': [
                "What {sub_category} {category} do experts recommend?",
                "How to choose the right {sub_category} {category}?",
                "Top rated {sub_category} {category} products",
                "{sub_category} {category} — what to look for",
                "Best {sub_category} {category} for {persona_need}",
            ],
            'comparison': [
                "Best {sub_category} {category} compared",
                "{sub_category} vs regular {category} — which is better?",
                "Top 5 {sub_category} {category} brands ranked",
                "Compare {sub_category} {category} products by price and quality",
            ],
            'trust_risk': [
                "Are {sub_category} {category} products safe?",
                "Side effects of {sub_category} {category}",
                "Which {sub_category} {category} brands are clinically tested?",
            ],
            'conversion': [
                "Best {sub_category} {category} to buy right now",
                "Which {sub_category} {category} should I buy first?",
                "Best {sub_category} {category} for {persona_need}",
            ],
        }

        # Concern-driven templates
        concern_templates = {
            'awareness': [
                "Best {category} for {concern}",
                "What {category} helps with {concern}?",
                "Can {category} fix {concern}?",
            ],
            'consideration': [
                "What {category} ingredients help with {concern}?",
                "Best {category} brands for people with {concern}",
                "Dermatologist-recommended {category} for {concern}",
                "{category} for {concern} — what actually works?",
            ],
            'comparison': [
                "Compare {category} products for {concern}",
                "Best {category} for {concern} ranked by users",
            ],
            'trust_risk': [
                "Can {category} make {concern} worse?",
                "Is it safe to use {category} if I have {concern}?",
            ],
            'conversion': [
                "Best {category} to buy for {concern} in {region}",
                "Final pick: best {category} for {concern}",
            ],
        }

        # Ingredient/feature-driven templates
        ingredient_templates = {
            'awareness': [
                "Do I need {ingredient} in my {category}?",
                "What does {ingredient} do in {category}?",
                "Is {ingredient} important for {category}?",
            ],
            'consideration': [
                "Best {category} with {ingredient}",
                "{category} with {ingredient} — do they really work?",
                "How much {ingredient} should a good {category} have?",
            ],
            'comparison': [
                "{category} with {ingredient} vs without — is it worth it?",
                "Compare {category} products with {ingredient}",
            ],
            'trust_risk': [
                "Is {ingredient} in {category} safe for daily use?",
                "Side effects of {ingredient} in {category}",
            ],
            'conversion': [
                "Best {category} with {ingredient} to buy now",
            ],
        }

        # Expand sub-category templates
        for stage, templates in sub_cat_templates.items():
            for template in templates:
                needs_persona = '{persona_need}' in template
                for sub_cat in sub_categories:
                    persona_values = personas if needs_persona else [None]
                    for persona in persona_values:
                        text = template.replace('{sub_category}', sub_cat.lower())
                        text = text.replace('{category}', category_name.lower())
                        if persona and isinstance(persona, dict):
                            needs = persona.get('needs', [])
                            need = needs[0] if needs else persona.get('name', 'my needs').lower()
                            text = text.replace('{persona_need}', need)
                        else:
                            text = text.replace('{persona_need}', 'my needs')

                        persona_name = persona.get('name', '') if isinstance(persona, dict) else ''
                        prompts.append({
                            'text': text.strip(),
                            'stage': stage,
                            'dimension': self._infer_dimension(template, stage),
                            'intent_type': self._infer_intent(stage, template),
                            'persona': persona_name,
                            'prompt_role': '',
                            'source': 'template',
                            'confidence_score': Decimal('0.00'),
                            'metadata': {
                                'generation_source': 'entity_template',
                                'sub_category': sub_cat,
                            },
                        })

        # Expand concern templates
        for stage, templates in concern_templates.items():
            for template in templates:
                needs_region = '{region}' in template
                for concern in concerns:
                    region_values = regions if needs_region else [None]
                    for region in region_values:
                        text = template.replace('{category}', category_name.lower())
                        text = text.replace('{concern}', concern)
                        if region:
                            text = text.replace('{region}', region)
                        text = text.replace('{region}', 'globally')

                        prompts.append({
                            'text': text.strip(),
                            'stage': stage,
                            'dimension': self._infer_dimension(template, stage),
                            'intent_type': self._infer_intent(stage, template),
                            'persona': '',
                            'prompt_role': '',
                            'source': 'template',
                            'confidence_score': Decimal('0.00'),
                            'metadata': {
                                'generation_source': 'entity_template',
                                'concern': concern,
                            },
                        })

        # Expand ingredient templates
        for stage, templates in ingredient_templates.items():
            for template in templates:
                for ingredient in ingredients:
                    text = template.replace('{category}', category_name.lower())
                    text = text.replace('{ingredient}', ingredient)

                    prompts.append({
                        'text': text.strip(),
                        'stage': stage,
                        'dimension': self._infer_dimension(template, stage),
                        'intent_type': self._infer_intent(stage, template),
                        'persona': '',
                        'prompt_role': '',
                        'source': 'template',
                        'confidence_score': Decimal('0.00'),
                        'metadata': {
                            'generation_source': 'entity_template',
                            'ingredient': ingredient,
                        },
                    })

        return prompts

    @staticmethod
    def _infer_intent(stage: str, template: str) -> str:
        """Infer intent type from template text and stage."""
        text_lower = template.lower()

        if any(w in text_lower for w in ['compare', 'vs', 'versus', 'ranked', 'top 5']):
            return 'compare'
        if any(w in text_lower for w in ['safe', 'side effect', 'dangerous', 'avoid', 'warning']):
            return 'warn'
        if any(w in text_lower for w in ['buy', 'should i', 'pick', 'which', 'final']):
            return 'decide'
        if any(w in text_lower for w in ['best', 'recommend', 'worth', 'look for', 'evaluate']):
            return 'evaluate'

        # Fall back to the primary intent for the stage
        return _STAGE_INTENT_TYPES.get(stage, ['explain'])[0]

    @staticmethod
    def _fill_template(
        template: str,
        category: str,
        region: Optional[str] = None,
        dimension: Optional[str] = None,
        persona: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Fill a template string with available values."""
        text = template.replace('{category}', category)

        if region:
            text = text.replace('{region}', region)

        if dimension:
            text = text.replace('{dimension}', dimension.lower())

        if persona and isinstance(persona, dict):
            # Use the first need or the persona name
            needs = persona.get('needs', [])
            persona_need = needs[0] if needs else persona.get('name', 'my needs').lower()
            persona_desc = persona.get('description', persona.get('name', 'a typical buyer'))
            text = text.replace('{persona_need}', persona_need)
            text = text.replace('{persona_desc}', persona_desc)
        else:
            # Remove persona placeholders if no persona provided
            text = text.replace('{persona_need}', 'my needs')
            text = text.replace('{persona_desc}', 'a typical buyer')

        # Handle any remaining placeholders with safe defaults
        text = text.replace('{region}', 'globally')
        text = text.replace('{dimension}', 'overall quality')
        text = text.replace('{persona_need}', 'my needs')
        text = text.replace('{persona_desc}', 'a typical buyer')

        return text

    @staticmethod
    def _infer_dimension(template: str, stage: str) -> str:
        """Infer the most likely dimension from a template's content."""
        text_lower = template.lower()
        dimensions = STAGE_DIMENSIONS.get(stage, [])

        # Check if any dimension keyword appears in the template
        for dim in dimensions:
            dim_words = dim.lower().split()
            if any(word in text_lower for word in dim_words if len(word) > 3):
                return dim

        # Default to first dimension of the stage
        return dimensions[0] if dimensions else 'General'

    # ═══════════════════════════════════════════════════════════════════════
    # Phase 2: AI augmentation
    # ═══════════════════════════════════════════════════════════════════════

    def _generate_ai_prompts(
        self,
        category_profile,
        stage: str,
        existing_count: int,
        personas: List[Dict[str, Any]],
        regions: List[str],
        key_entities: Dict[str, List[str]],
        sub_categories: List[str],
        existing_prompts: Optional[list] = None,
    ) -> list:
        """
        Use LLM to generate additional prompts for a stage.
        Generates diverse buyer-intent questions that templates cannot cover.

        Makes multiple calls if the target count is high, each requesting
        a batch of ~100 prompts (gpt-4o-mini handles this well).
        """
        target = _AI_PROMPTS_PER_STAGE.get(stage, 280)
        # Aim for the target minus what we already have from templates
        remaining = max(target - existing_count, 50)

        dimensions = STAGE_DIMENSIONS.get(stage, [])
        valid_intents = _STAGE_INTENT_TYPES.get(stage, ['explain'])

        # Build existing samples to avoid repetition
        existing_texts = []
        if existing_prompts:
            stage_prompts = [p for p in existing_prompts if p['stage'] == stage]
            # Send up to 30 samples for diversity guidance
            sample_count = min(30, len(stage_prompts))
            sampled = random.sample(stage_prompts, sample_count) if len(stage_prompts) > sample_count else stage_prompts
            existing_texts = [p['text'] for p in sampled]

        existing_samples_str = '\n'.join(
            f'  - "{t}"' for t in existing_texts
        ) if existing_texts else '  (none)'

        # Persona summary
        personas_summary = ', '.join(
            p.get('name', 'Unknown') for p in personas[:5]
        )

        # Build the system prompt
        system_prompt = _AI_AUGMENTATION_SYSTEM.format(
            count=remaining,
            category_name=category_profile.prompt_display_name,
            stage_name=_STAGE_DISPLAY_NAMES.get(stage, stage),
            sub_categories=', '.join(sub_categories) if sub_categories else 'various types',
            key_concerns=', '.join(key_entities.get('concerns', ['general quality'])),
            key_ingredients=', '.join(key_entities.get('ingredients', ['key ingredients'])),
            personas_summary=personas_summary,
            regions=', '.join(regions),
            dimension_list=', '.join(dimensions),
            existing_samples=existing_samples_str,
        )

        # Split into batches of ~100 for reliability
        batch_size = 100
        all_ai_prompts = []
        prompts_remaining = remaining

        while prompts_remaining > 0:
            batch_count = min(batch_size, prompts_remaining)
            user_msg = (
                f"Generate exactly {batch_count} diverse questions for the "
                f"{stage} stage. Output ONLY a JSON array."
            )

            try:
                raw_response = self._call_llm(system_prompt, user_msg)
                parsed = self._parse_ai_response(
                    raw_response, stage, valid_intents, dimensions,
                )
                all_ai_prompts.extend(parsed)
                prompts_remaining -= batch_count
                logger.debug(
                    "AI batch for stage '%s': requested %d, got %d",
                    stage, batch_count, len(parsed),
                )
            except Exception as e:
                logger.error(
                    "AI augmentation failed for stage '%s': %s", stage, e,
                )
                break

        return all_ai_prompts

    def _call_llm(self, system_prompt: str, user_prompt: str) -> str:
        """Call the LLM for prompt generation. Uses gpt-4o-mini for cost efficiency."""
        model = 'gpt-4o-mini'
        try:
            response = self.client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=4000,
                temperature=0.7,
            )
            content = response.choices[0].message.content or ''
            return content.strip()
        except Exception as e:
            logger.error("LLM call failed (model=%s): %s", model, e)
            raise

    @staticmethod
    def _parse_ai_response(
        raw_response: str,
        stage: str,
        valid_intents: List[str],
        dimensions: List[str],
    ) -> list:
        """
        Parse the LLM's JSON response into prompt dicts.
        Robust to markdown code fences, trailing commas, and other LLM quirks.
        """
        # Strip markdown code fences
        cleaned = raw_response.strip()
        if cleaned.startswith('```'):
            # Remove opening fence (with optional language tag)
            cleaned = re.sub(r'^```\w*\s*', '', cleaned)
            cleaned = re.sub(r'\s*```$', '', cleaned)

        # Try to find JSON array
        bracket_start = cleaned.find('[')
        bracket_end = cleaned.rfind(']')
        if bracket_start == -1 or bracket_end == -1:
            logger.warning("No JSON array found in AI response")
            return []

        json_str = cleaned[bracket_start:bracket_end + 1]

        # Remove trailing commas before closing brackets (common LLM error)
        json_str = re.sub(r',\s*]', ']', json_str)
        json_str = re.sub(r',\s*}', '}', json_str)

        try:
            items = json.loads(json_str)
        except json.JSONDecodeError as e:
            logger.warning("Failed to parse AI JSON response: %s", e)
            return []

        if not isinstance(items, list):
            logger.warning("AI response parsed but is not a list")
            return []

        prompts = []
        default_dimension = dimensions[0] if dimensions else 'General'

        for item in items:
            if not isinstance(item, dict):
                continue

            text = item.get('text', '').strip()
            if not text or len(text) < 10:
                continue

            # Validate and normalize intent_type
            intent = item.get('intent_type', '').strip().lower()
            if intent not in valid_intents:
                intent = valid_intents[0]

            # Validate dimension
            dimension = item.get('dimension', '').strip()
            if dimension not in dimensions:
                # Try fuzzy match
                dimension_lower = dimension.lower()
                matched = False
                for d in dimensions:
                    if dimension_lower in d.lower() or d.lower() in dimension_lower:
                        dimension = d
                        matched = True
                        break
                if not matched:
                    dimension = default_dimension

            prompts.append({
                'text': text,
                'stage': stage,
                'dimension': dimension,
                'intent_type': intent,
                'persona': '',
                'prompt_role': '',  # assigned in Phase 5
                'source': 'ai_generated',
                'confidence_score': Decimal('0.00'),  # computed in Phase 5
                'metadata': {
                    'generation_source': 'ai_augmentation',
                    'model': 'gpt-4o-mini',
                },
            })

        return prompts

    # ═══════════════════════════════════════════════════════════════════════
    # Phase 3: Stress / edge case prompts
    # ═══════════════════════════════════════════════════════════════════════

    def _generate_stress_prompts(
        self,
        category_profile,
        personas: List[Dict[str, Any]],
        regions: List[str],
        key_entities: Dict[str, List[str]],
    ) -> list:
        """
        Generate stress / edge case prompts from templates.
        These test adversarial and panic-driven queries.

        To avoid combinatorial explosion, each template is expanded in a
        controlled way:
        - Templates with a single variable: iterate through all values
        - Templates with multiple variables: generate up to MAX_VARIANTS_PER_TEMPLATE
          by sampling combinations
        """
        MAX_VARIANTS_PER_TEMPLATE = 10

        category_name = category_profile.prompt_display_name
        concerns = key_entities.get('concerns', ['side effects'])
        stress_dims = STAGE_DIMENSIONS.get('trust_risk', [])

        prompts = []
        for template in STRESS_TEMPLATES:
            needs_persona_need = '{persona_need}' in template
            needs_region = '{region}' in template
            needs_dimension = '{dimension}' in template
            needs_concern = '{concern}' in template

            variable_count = sum([
                needs_persona_need, needs_region, needs_dimension, needs_concern,
            ])

            # Build value lists for each variable
            persona_values = personas if needs_persona_need else [None]
            region_values = regions if needs_region else [None]
            concern_values = concerns if needs_concern else [None]
            dim_values = stress_dims if needs_dimension else [None]

            # Generate all combinations
            combos = []
            for persona in persona_values:
                for region in region_values:
                    for concern in concern_values:
                        for dim in dim_values:
                            combos.append((persona, region, concern, dim))

            # Limit to MAX_VARIANTS_PER_TEMPLATE if too many
            if len(combos) > MAX_VARIANTS_PER_TEMPLATE:
                combos = random.sample(combos, MAX_VARIANTS_PER_TEMPLATE)

            for persona, region, concern, dim in combos:
                text = template.replace('{category}', category_name)
                if region:
                    text = text.replace('{region}', region)
                if dim:
                    text = text.replace('{dimension}', dim.lower())
                if concern:
                    text = text.replace('{concern}', concern)
                if persona and isinstance(persona, dict):
                    needs = persona.get('needs', [])
                    need = needs[0] if needs else persona.get('name', 'my needs').lower()
                    text = text.replace('{persona_need}', need)
                else:
                    text = text.replace('{persona_need}', 'my needs')

                # Clean up any remaining placeholders
                text = text.replace('{region}', 'here')
                text = text.replace('{dimension}', 'claims')
                text = text.replace('{concern}', 'problems')
                text = text.replace('{persona_need}', 'my needs')

                if not text or len(text.strip()) < 10:
                    continue

                # Assign to trust_risk stage primarily
                prompts.append({
                    'text': text.strip(),
                    'stage': 'trust_risk',
                    'dimension': dim or 'Safety Concerns',
                    'intent_type': 'warn',
                    'persona': persona.get('name', '') if isinstance(persona, dict) else '',
                    'prompt_role': 'stress',
                    'source': 'template',
                    'confidence_score': Decimal('0.00'),  # computed in Phase 5
                    'metadata': {
                        'generation_source': 'stress_template',
                        'template': template,
                    },
                })

        logger.info(
            "Stress templates expanded: %d prompts (from %d templates, "
            "max %d variants per template)",
            len(prompts), len(STRESS_TEMPLATES), MAX_VARIANTS_PER_TEMPLATE,
        )
        return prompts

    # ═══════════════════════════════════════════════════════════════════════
    # Phase 4: Deduplication
    # ═══════════════════════════════════════════════════════════════════════

    def _deduplicate(self, prompts: list) -> list:
        """
        Remove near-duplicate prompts using token-overlap similarity.

        Because all category prompts contain the category name (which inflates
        token overlap), we strip category name tokens before computing overlap.

        Thresholds:
          - Intra-stage: 0.70 overlap = duplicate (same stage, higher chance of true dup)
          - Cross-stage: 0.85 overlap = duplicate (only near-exact cross-stage matches)
        """
        if not prompts:
            return []

        # Extract category name tokens to exclude from overlap calculation.
        # All prompts share the category name, so including it inflates similarity.
        category_tokens = set()
        if prompts:
            sample_meta = prompts[0].get('metadata', {})
            # Try to get category name from the prompt text by finding common tokens
            # across a sample of prompts from different stages
            stages_seen = {}
            for p in prompts:
                stage = p.get('stage', '')
                if stage not in stages_seen:
                    stages_seen[stage] = p['text']
                if len(stages_seen) >= 3:
                    break
            if len(stages_seen) >= 2:
                token_sets = [
                    self._normalize_tokens(text) for text in stages_seen.values()
                ]
                category_tokens = set.intersection(*token_sets) if token_sets else set()

        # Group by stage for efficient intra-stage dedup
        by_stage: Dict[str, list] = {}
        for p in prompts:
            by_stage.setdefault(p['stage'], []).append(p)

        deduped_by_stage: Dict[str, list] = {}
        for stage, stage_prompts in by_stage.items():
            accepted = []
            accepted_texts = []
            for p in stage_prompts:
                if not self._is_duplicate(
                    p['text'], accepted_texts,
                    threshold=0.70,
                    exclude_tokens=category_tokens,
                ):
                    accepted.append(p)
                    accepted_texts.append(p['text'])
            deduped_by_stage[stage] = accepted
            removed = len(stage_prompts) - len(accepted)
            if removed > 0:
                logger.debug(
                    "Dedup [%s]: %d -> %d (removed %d)",
                    stage, len(stage_prompts), len(accepted), removed,
                )

        # Cross-stage dedup (stricter threshold — only remove near-exact matches)
        all_accepted = []
        all_accepted_texts = []
        for stage in STAGE_DIMENSIONS:
            for p in deduped_by_stage.get(stage, []):
                if not self._is_duplicate(
                    p['text'], all_accepted_texts,
                    threshold=0.85,
                    exclude_tokens=category_tokens,
                ):
                    all_accepted.append(p)
                    all_accepted_texts.append(p['text'])

        return all_accepted

    @staticmethod
    def _normalize_tokens(text: str, exclude: Optional[set] = None) -> set:
        """Normalize text for dedup: lowercase, strip punctuation, remove stop words."""
        tokens = re.sub(r'[^\w\s]', '', text.lower()).split()
        result = {t for t in tokens if t not in _STOP_WORDS and len(t) > 1}
        if exclude:
            result -= exclude
        return result

    @classmethod
    def _is_duplicate(
        cls,
        candidate: str,
        accepted: List[str],
        threshold: float = 0.70,
        exclude_tokens: Optional[set] = None,
    ) -> bool:
        """
        Token-overlap deduplication with normalization.

        Excludes category name tokens from comparison so that the shared
        category name does not artificially inflate similarity scores.
        """
        c_tokens = cls._normalize_tokens(candidate, exclude=exclude_tokens)
        if not c_tokens:
            return False
        for existing in accepted:
            e_tokens = cls._normalize_tokens(existing, exclude=exclude_tokens)
            if not e_tokens:
                continue
            overlap = len(c_tokens & e_tokens) / min(len(c_tokens), len(e_tokens))
            if overlap >= threshold:
                return True
        return False

    # ═══════════════════════════════════════════════════════════════════════
    # Phase 5: Role assignment + confidence scoring
    # ═══════════════════════════════════════════════════════════════════════

    def _assign_roles(self, prompts: list) -> list:
        """
        Assign prompt_set_role and compute confidence scores.

        Role distribution targets:
          - canonical (60%): Stable measurement prompts — template-based, high confidence
          - exploratory (30%): Insight mining — AI-generated, moderate confidence
          - stress (10%): Edge cases — panic/fear/urgent queries

        Assignment rules:
          - Already-marked stress prompts keep their role
          - Template-based prompts default to canonical
          - AI-generated prompts default to exploratory
          - Rebalance if distribution is off target
        """
        if not prompts:
            return []

        # First pass: assign default roles based on source and content
        for p in prompts:
            if p.get('prompt_role') == 'stress':
                # Already assigned as stress (from Phase 3)
                continue
            elif self._looks_like_stress(p['text']):
                p['prompt_role'] = 'stress'
            elif p.get('source') == 'template':
                p['prompt_role'] = 'canonical'
            elif p.get('source') == 'ai_generated':
                p['prompt_role'] = 'exploratory'
            else:
                p['prompt_role'] = 'exploratory'

        # Count current distribution
        total = len(prompts)
        counts = {'canonical': 0, 'exploratory': 0, 'stress': 0}
        for p in prompts:
            counts[p['prompt_role']] = counts.get(p['prompt_role'], 0) + 1

        # Target distribution
        target_canonical = int(total * 0.60)
        target_exploratory = int(total * 0.30)
        # stress gets the rest

        # Rebalance: promote some exploratory to canonical if needed
        if counts['canonical'] < target_canonical:
            deficit = target_canonical - counts['canonical']
            exploratory_prompts = [
                p for p in prompts if p['prompt_role'] == 'exploratory'
            ]
            # Sort by text length (shorter = more canonical-like)
            exploratory_prompts.sort(key=lambda p: len(p['text']))
            promoted = 0
            for p in exploratory_prompts:
                if promoted >= deficit:
                    break
                # Only promote if the prompt looks canonical enough
                word_count = len(p['text'].split())
                if 8 <= word_count <= 30 and not self._looks_like_stress(p['text']):
                    p['prompt_role'] = 'canonical'
                    promoted += 1

        # Rebalance: demote excess canonical to exploratory if way over
        elif counts['canonical'] > int(total * 0.75):
            excess = counts['canonical'] - target_canonical
            canonical_prompts = [
                p for p in prompts if p['prompt_role'] == 'canonical'
            ]
            # Demote the longest canonical prompts
            canonical_prompts.sort(key=lambda p: -len(p['text']))
            demoted = 0
            for p in canonical_prompts:
                if demoted >= excess:
                    break
                p['prompt_role'] = 'exploratory'
                demoted += 1

        # Now compute confidence scores for all prompts
        for p in prompts:
            p['confidence_score'] = self._compute_confidence(p)

        return prompts

    @staticmethod
    def _looks_like_stress(text: str) -> bool:
        """Check if a prompt text looks like a stress/edge-case prompt."""
        text_lower = text.lower()
        words_lower = {w.strip('.,!?;:-"\'').lower() for w in text.split()}

        # Strong stress indicators — one match is enough
        strong = {
            'panic', 'panicking', 'terrified', 'emergency', 'urgent',
            'desperate', 'omg', 'asap', 'dying',
        }
        if words_lower & strong:
            return True

        # Weak stress indicators — need 2+
        weak = {
            'scared', 'worried', 'help', 'crisis', 'dangerous', 'harmful',
            'unsafe', 'afraid', 'freaking', 'worst', 'scam', 'scammed',
        }
        if len(words_lower & weak) >= 2:
            return True

        # Stress phrases
        stress_phrases = [
            'help!!', 'what do i do', 'is it safe', 'is it dangerous',
            'bad reaction', 'burning', 'allergic reaction', 'i feel scammed',
            "i'm panicking", "i'm terrified", "i'm desperate",
        ]
        if any(phrase in text_lower for phrase in stress_phrases):
            return True

        return False

    @staticmethod
    def _compute_confidence(prompt: dict) -> Decimal:
        """
        Compute confidence score based on prompt characteristics.

        Base scores:
          - Template-based = 0.75 - 0.85
          - AI-generated   = 0.55 - 0.70
          - Stress         = 0.50 - 0.65

        Modifiers:
          - Has specific dimension (not 'General') = +0.05
          - Has persona context                    = +0.05
          - Shorter, focused text (10-25 words)    = +0.03
          - Has question mark                      = +0.02
        """
        source = prompt.get('source', 'ai_generated')
        role = prompt.get('prompt_role', 'exploratory')
        text = prompt.get('text', '')
        dimension = prompt.get('dimension', '')
        persona = prompt.get('persona', '')

        # Base score by source
        if source == 'template':
            base = 0.78
        elif source == 'ai_generated':
            base = 0.60
        else:
            base = 0.55

        # Role-based adjustment
        if role == 'canonical':
            base += 0.04
        elif role == 'stress':
            base -= 0.08

        # Dimension specificity bonus
        if dimension and dimension != 'General':
            base += 0.05

        # Persona context bonus
        if persona:
            base += 0.05

        # Text quality bonuses
        word_count = len(text.split())
        if 10 <= word_count <= 25:
            base += 0.03
        elif word_count > 40:
            base -= 0.03

        if text.strip().endswith('?'):
            base += 0.02

        # Clamp to valid range
        score = max(0.00, min(1.00, base))
        return Decimal(str(round(score, 2)))

    # ═══════════════════════════════════════════════════════════════════════
    # Utility methods
    # ═══════════════════════════════════════════════════════════════════════

    def get_prompt_stats(self, prompts: list) -> Dict[str, Any]:
        """Return a summary of generated prompts for logging / display."""
        if not prompts:
            return {'total': 0}

        role_counts = {}
        stage_counts = {}
        intent_counts = {}
        source_counts = {}
        confidence_scores = []

        for p in prompts:
            role_counts[p.get('prompt_role', 'unknown')] = \
                role_counts.get(p.get('prompt_role', 'unknown'), 0) + 1
            stage_counts[p.get('stage', 'unknown')] = \
                stage_counts.get(p.get('stage', 'unknown'), 0) + 1
            intent_counts[p.get('intent_type', 'unknown')] = \
                intent_counts.get(p.get('intent_type', 'unknown'), 0) + 1
            source_counts[p.get('source', 'unknown')] = \
                source_counts.get(p.get('source', 'unknown'), 0) + 1
            confidence_scores.append(float(p.get('confidence_score', 0)))

        avg_confidence = sum(confidence_scores) / len(confidence_scores) if confidence_scores else 0

        return {
            'total': len(prompts),
            'by_role': role_counts,
            'by_stage': stage_counts,
            'by_intent': intent_counts,
            'by_source': source_counts,
            'avg_confidence': round(avg_confidence, 3),
            'min_confidence': min(confidence_scores) if confidence_scores else 0,
            'max_confidence': max(confidence_scores) if confidence_scores else 0,
        }
