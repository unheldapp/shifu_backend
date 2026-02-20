"""
Service layer for Decision Space operations.
Handles export, OpenAI integration, and business logic.

Prompt generation uses a natural-template pipeline:
  Phase 1 — Research & Context Gathering (web search)
  Phase 2 — Persona-Driven Generation (15 calls: 3 types × 5 stages)
  Phase 3 — Quality Filtering + Post-Hoc Role Classification

Architecture:
  - Rich persona-based system prompts with emotional context
  - CSV output (dimension, text) — encourages tight one-liner prompts
  - Post-hoc role classification (canonical/exploratory/stress) deterministically
  - B2B/B2C market isolation
  - Deduplication (normalized tokens, 0.55-0.60 thresholds)
  - Cross-contamination quality gate
  - Temperature 0.55 for focused, constraint-respecting output
  - Generic: category-level, no brand references, dimension names only
  - Brand_aware: comparison-shopping intent, "which brand" language
  - Brand_specific: full brand + product + competitor context
"""
import json
import re
import logging
from decimal import Decimal
from typing import Dict, Any, List, Optional, Tuple
from django.conf import settings
from .models import (
    DecisionSpace, DecisionStage, DecisionDimension,
    DecisionPrompt, CompetitorContext,
)

logger = logging.getLogger(__name__)

# ═══════════════════════════════════════════════════════════════════════════
# STOP WORDS for improved deduplication (Improvement #5)
# ═══════════════════════════════════════════════════════════════════════════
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

# ═══════════════════════════════════════════════════════════════════════════
# MARKET-SCOPED STAGE TEMPLATES (Improvement #2)
# ═══════════════════════════════════════════════════════════════════════════
B2C_STAGES = [
    ('Awareness', 'Initial discovery — buyer realizes they have a need'),
    ('Research', 'Active information gathering — reading reviews, asking friends'),
    ('Compare', 'Side-by-side comparison of shortlisted options'),
    ('Trust', 'Risk assessment — can I trust this brand/product?'),
    ('Buy', 'Final purchase decision and post-purchase validation'),
]

B2B_STAGES = [
    ('Need Assessment', 'Organization identifies a gap or requirement'),
    ('Vendor Discovery', 'Finding potential vendors and solutions'),
    ('Evaluation', 'Technical evaluation, demos, pilot programs'),
    ('Procurement', 'Pricing negotiation, compliance, contract review'),
    ('Deployment', 'Implementation decision, training, rollout planning'),
]

# ═══════════════════════════════════════════════════════════════════════════
# MARKET-SCOPED SYSTEM PROMPTS (Improvement #2)
# ═══════════════════════════════════════════════════════════════════════════

_B2C_SYSTEM_PROMPT = """\
You are a consumer behaviour researcher who studies how real people search for products online.

RULES — every prompt you write must follow ALL of these:
1. Sound like a REAL person typing into ChatGPT or Google — casual, specific, sometimes messy.
2. Keep most prompts under 25 words, but longer (up to 35) is fine when natural.
3. First person singular: "I", "my", "me". Never "we" or "our facility".
4. Emotional language is OK — worry, excitement, frustration are natural.
5. No jargon, no marketing-speak, no corporate vocabulary.
6. Vary structure: questions, commands ("compare…"), half-sentences ("best X for…").
7. Personas are individual consumers: parents, patients, students, shoppers.
"""

_B2B_SYSTEM_PROMPT = """\
You are a B2B procurement research analyst who studies how organizations evaluate vendors.

RULES — every prompt you write must follow ALL of these:
1. Sound like a procurement manager, department head, or IT lead typing into an AI assistant.
2. Can be up to 40 words — professionals write more precisely but still concisely.
3. Use "we", "our team", "our facility", "our organization". Never "I" in isolation.
4. Technical terms are OK — ROI, SLA, compliance, integration, scalability.
5. Formal but not stiff — professional tone, not academic.
6. Include role context where natural: "as a hospital administrator…", "for our procurement team…"
7. Personas: procurement managers, clinical directors, IT administrators, department heads, CFOs.
"""

# Cross-contamination detection patterns (Improvement #6)

_B2B_SMELL_PATTERNS = [
    re.compile(r'\b(procurement|vendor|RFP|SLA|compliance|scalab|enterprise|deploy|integration)\b', re.I),
]
_B2C_SMELL_PATTERNS = [
    re.compile(r'\b(I feel|I\'m scared|I\'m worried|my family|as a mom|as a parent|as a dad|my kid|my child|my baby|personally|emotional|scared|terrified|panicking)\b', re.I),
]

# ═══════════════════════════════════════════════════════════════════════════
# STRESS INDICATORS for post-hoc role classification
# ═══════════════════════════════════════════════════════════════════════════
# Strong indicators: unambiguously panic even alone (1 match → stress)
_STRESS_STRONG = frozenset({
    'panic', 'panicking', 'terrified', 'emergency', 'urgent',
    'desperate', 'omg', 'asap', 'dying',
})
# Weak indicators: ambiguous alone ("help dry skin", "broke the bank").
# Require 2+ weak matches, OR 1 weak + context from a stress phrase.
_STRESS_WEAK = frozenset({
    'scared', 'worried', 'help', 'crisis', 'dangerous', 'harmful',
    'unsafe', 'dead', 'failed', 'broke', 'broken', 'wrong', 'error',
    'afraid', 'freaking', 'worst',
})
_STRESS_INDICATORS = _STRESS_STRONG | _STRESS_WEAK
_STRESS_PHRASES = [
    'what do i do', 'what to do', 'what should i do', 'help me', 'help!!',
    'is it safe', 'is it dangerous', 'went wrong', 'something happened',
    'not working', 'stopped working', 'what happens if', 'what if',
    "i'm freaking out", 'is this normal', 'eyes are burning', 'face is burning',
    'skin is burning', 'burning and red', 'red and itchy', 'stings badly',
]


class DecisionSpaceExportService:
    """
    Service for exporting decision spaces in machine-readable format.
    Output is consumable by sampling engine, framing detection, and influence modeling.
    """
    
    def export_decision_space(self, decision_space: DecisionSpace) -> Dict[str, Any]:
        stages_data = []
        for stage in decision_space.stages.all().order_by('order'):
            dimensions_data = []
            for dimension in stage.dimensions.all().order_by('-weight'):
                prompts_data = [
                    {
                        'id': prompt.id,
                        'text': prompt.text,
                        'confidence_level': prompt.confidence_level,
                        'prompt_type': prompt.prompt_type,
                        'prompt_set_role': prompt.prompt_set_role,
                        'metadata': prompt.metadata
                    }
                    for prompt in dimension.prompts.all()
                ]
                dimensions_data.append({
                    'id': dimension.id,
                    'name': dimension.name,
                    'weight': float(dimension.weight),
                    'description': dimension.description,
                    'prompts': prompts_data,
                    'prompt_count': len(prompts_data)
                })
            total_weight = sum(float(d['weight']) for d in dimensions_data)
            stages_data.append({
                'id': stage.id,
                'name': stage.name,
                'order': stage.order,
                'description': stage.description,
                'dimensions': dimensions_data,
                'dimension_count': len(dimensions_data),
                'total_weight': float(total_weight)
            })
        competitors_data = [
            {
                'id': comp.id,
                'name': comp.name,
                'type': comp.competitor_type,
                'metadata': comp.metadata
            }
            for comp in decision_space.competitors.all()
        ]
        return {
            'decision_space': {
                'id': decision_space.id,
                'brand_id': decision_space.brand_id,
                'brand_name': decision_space.brand_name,
                'vertical': decision_space.vertical,
                'target_market': decision_space.target_market,
                'version': decision_space.version,
                'is_active': decision_space.is_active,
                'metadata': decision_space.metadata,
                'created_at': decision_space.created_at.isoformat(),
                'updated_at': decision_space.updated_at.isoformat()
            },
            'stages': stages_data,
            'competitors': competitors_data,
            'summary': {
                'total_stages': len(stages_data),
                'total_dimensions': sum(len(s['dimensions']) for s in stages_data),
                'total_prompts': sum(
                    len(d['prompts']) for s in stages_data for d in s['dimensions']
                ),
                'total_competitors': len(competitors_data)
            }
        }

    def export_for_sampling(self, decision_space: DecisionSpace) -> List[Dict[str, Any]]:
        prompts_list = []
        for stage in decision_space.stages.all().order_by('order'):
            for dimension in stage.dimensions.all():
                for prompt in dimension.prompts.all():
                    prompts_list.append({
                        'prompt_id': prompt.id,
                        'text': prompt.text,
                        'confidence_level': prompt.confidence_level,
                        'stage': {'id': stage.id, 'name': stage.name, 'order': stage.order},
                        'dimension': {'id': dimension.id, 'name': dimension.name, 'weight': float(dimension.weight)},
                        'decision_space': {
                            'brand_id': decision_space.brand.brand_id,
                            'brand_name': decision_space.brand.name,
                            'vertical': decision_space.vertical,
                            'target_market': decision_space.target_market,
                            'version': decision_space.version
                        }
                    })
        return prompts_list


class OpenAIService:
    """
    Natural-template prompt generation service with market-isolated pipelines.

    Features:
      - Rich persona-based system prompts with emotional context
      - CSV output format (dimension, text) for tight one-liner prompts
      - Post-hoc role classification: canonical / exploratory / stress
      - B2B / B2C market isolation
      - Relaxed quality gates — keeps natural-sounding prompts
      - Dedup: normalized tokens, 0.55-0.60 thresholds
      - Cross-contamination quality gate (relaxed)
      - Temperature 0.55 for focused output
      - Comparison stage enforcement with recovery
    """

    def __init__(self):
        self.api_key = settings.OPENAI_API_KEY
        self.model = settings.OPENAI_MODEL
        self.base_url = settings.OPENAI_BASE_URL
        self.generation_model = getattr(settings, 'OPENAI_GENERATION_MODEL', 'gpt-4o')
        self._client = None

    # ═══════════════════════════════════════════════════════════════════════
    # Client helpers
    # ═══════════════════════════════════════════════════════════════════════

    def _get_client(self):
        if self._client is None:
            from openai import OpenAI
            self._client = OpenAI(
                api_key=self.api_key,
                base_url=(self.base_url if self.base_url != 'https://api.openai.com/v1' else None),
            )
        return self._client

    @property
    def _has_api_key(self) -> bool:
        return bool(self.api_key) and self.api_key not in ['dummy-key-replace-me', 'your-actual-api-key-here']

    def _chat(self, system: str, user: str, max_tokens: int = 2000, temperature: float = None) -> str:
        client = self._get_client()
        is_gpt5 = 'gpt-5' in self.generation_model.lower()
        params: Dict[str, Any] = {
            'model': self.generation_model,
            'messages': [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
        }
        if is_gpt5:
            params['max_completion_tokens'] = max(max_tokens, 4000)
            # gpt-5-mini only supports default temperature (1) — don't set it
        else:
            params['max_tokens'] = max_tokens
            params['temperature'] = temperature if temperature is not None else 0.7
        resp = client.chat.completions.create(**params)
        content = resp.choices[0].message.content or ''
        if not content.strip() and resp.choices[0].finish_reason == 'length':
            logger.warning("_chat: empty content with finish_reason=length, retrying with more tokens")
            if is_gpt5:
                params['max_completion_tokens'] = 8000
            else:
                params['max_tokens'] = max_tokens * 2
            resp = client.chat.completions.create(**params)
            content = resp.choices[0].message.content or ''
        return content.strip()

    def _web_search(self, query: str) -> str:
        client = self._get_client()
        try:
            model = self.generation_model if self.generation_model in ['gpt-5', 'gpt-5-mini'] else 'gpt-5-mini'
            resp = client.responses.create(model=model, tools=[{"type": "web_search"}], input=query)
            text = resp.output_text or ''
            if text:
                return text
            logger.warning("web_search returned empty, falling back to chat")
        except Exception as exc:
            logger.warning("web_search failed (%s), falling back to chat", exc)
        return self._chat("You are a research assistant. Answer concisely with factual information.", query, max_tokens=2000)

    # ═══════════════════════════════════════════════════════════════════════
    # PHASE 1 — Research & Context Gathering
    # ═══════════════════════════════════════════════════════════════════════

    def research_brand_context(
        self, brand_name: str, specific_category: str,
        website: str = '', products: Optional[List[str]] = None,
        description: str = '',
    ) -> Dict[str, Any]:
        if not self._has_api_key:
            return self._fallback_brand_context(brand_name, specific_category, products, description)

        product_hint = ', '.join(products[:5]) if products else 'unknown'

        system = (
            "You are a brand intelligence analyst. Research the given brand thoroughly "
            "using web search, then return a comprehensive JSON profile.\n\n"
            "Return ONLY valid JSON with these exact keys:\n"
            "{\n"
            '  "brand_summary": "3-4 sentence overview of what the brand does, its founding story, '
            'scale, and what makes it notable",\n'
            '  "products": ["list of 5-10 specific product names/SKUs the brand actually sells"],\n'
            '  "buyer_concerns": ["list of 5-8 real concerns buyers have, phrased as questions or '
            'worries a customer would actually express, e.g. \'Is the organic certification legitimate?\'"],\n'
            '  "review_themes": ["list of 5-8 recurring themes from actual customer reviews — both '
            'positive and negative, e.g. \'Fresh taste and quality\', \'Delivery delays\'"],\n'
            '  "market_position": "one phrase describing market positioning, e.g. \'premium organic '
            'challenger brand in Indian dairy\'",\n'
            '  "key_differentiators": ["list of 4-6 specific things that make this brand different '
            'from competitors — real factual differentiators, not marketing fluff"]\n'
            "}\n\n"
            "IMPORTANT:\n"
            "- Products must be REAL product names this brand sells, not generic categories\n"
            "- Buyer concerns must reflect what REAL customers worry about for this specific brand\n"
            "- Review themes must come from actual customer feedback patterns\n"
            "- Key differentiators must be factual and specific to this brand\n"
            "- If you cannot find specific information, still provide your best assessment "
            "based on the brand's category and positioning"
        )

        user = (
            f"Research the brand \"{brand_name}\" in the {specific_category} space.\n"
            f"Website: {website or 'N/A'}\n"
            f"Known products: {product_hint}\n"
            f"Description: {description or 'N/A'}\n\n"
            f"Search the web for: {brand_name} products, {brand_name} reviews, "
            f"{brand_name} customer feedback, and {brand_name} vs competitors.\n"
            f"Then compile a thorough brand intelligence profile."
        )

        try:
            # Use web search to gather real data about the brand
            search_queries = [
                f"{brand_name} {specific_category} products reviews",
            ]
            if website:
                search_queries[0] += f" site:{website}"

            raw = self._web_search(search_queries[0])

            if raw and len(raw) > 100:
                parsed = self._chat(
                    system,
                    f"Based on this research about {brand_name}:\n\n"
                    f"{raw[:4000]}\n\n"
                    f"Additional context — Website: {website or 'N/A'}, "
                    f"Known products: {product_hint}, "
                    f"Description: {description or 'N/A'}\n\n"
                    f"Compile the brand intelligence JSON profile.",
                    max_tokens=2000,
                    temperature=0.2,
                )
            else:
                parsed = self._chat(system, user, max_tokens=2000, temperature=0.2)

            data = self._safe_json(parsed)
            if data and isinstance(data, dict) and data.get('brand_summary'):
                # Merge in user-provided products
                if products:
                    existing = set(p.lower() for p in data.get('products', []))
                    for p in products:
                        if p.lower() not in existing:
                            data.setdefault('products', []).append(p)
                return data
        except Exception as exc:
            logger.warning("research_brand_context failed: %s", exc)
        return self._fallback_brand_context(brand_name, specific_category, products, description)

    @staticmethod
    def _fallback_brand_context(brand_name, specific_category, products=None, description=''):
        return {
            'brand_summary': description or f'{brand_name} operates in {specific_category}.',
            'products': products or [],
            'buyer_concerns': ['product reliability', 'pricing', 'ease of use', 'customer support', 'quality and accuracy'],
            'review_themes': [],
            'market_position': 'emerging player',
            'key_differentiators': [],
        }

    # ── Competitor Discovery (market-aware, region/product-aware) ────────

    def discover_competitors(
        self, brand_name: str, specific_category: str,
        region_context: str = '', seed_competitors: Optional[List[str]] = None,
        brand_products: Optional[List[str]] = None,
        decision_space: Optional['DecisionSpace'] = None,
        target_market: str = 'B2C',
    ) -> List[Dict[str, str]]:
        """
        Discover competitors with region/product/market awareness.
        B2C finds consumer brands, B2B finds enterprise vendors.
        """
        if not self._has_api_key:
            return self._fallback_competitors(brand_name, specific_category)

        seed_hint = f"\n\nKnown competitors (validate and find MORE): {', '.join(seed_competitors[:5])}" if seed_competitors else ''
        product_hint = f"\nBrand's products: {', '.join(brand_products[:6])}" if brand_products else ''

        market_hint = (
            "Focus on enterprise/B2B vendors and institutional suppliers."
            if target_market == 'B2B' else
            "Focus on consumer-facing brands that individual buyers compare."
        )

        system = (
            "You are a competitive intelligence analyst specializing in market mapping.\n"
            f"{market_hint}\n"
            "Return ONLY a valid JSON array of competitor objects.\n"
            "Each object: {\"name\": ..., \"type\": \"primary\"|\"substitute\"|\"generic\", "
            "\"description\": ..., \"overlap_area\": ...}"
        )
        user = (
            f"Map the competitive landscape for \"{brand_name}\" "
            f"in the {specific_category} {target_market} market{region_context}.\n"
            f"{product_hint}\n{seed_hint}\n\n"
            f"Find 8-12 total: 5-8 direct competitors + 2-3 substitutes."
        )

        competitors = []
        try:
            search_query = f"{brand_name} {target_market} competitors {specific_category}"
            if region_context:
                search_query += f" {region_context}"
            raw = self._web_search(search_query)
            if raw and len(raw) > 50:
                parsed = self._chat(system, f"Based on this research:\n\n{raw[:3000]}\n\nExtract competitors.{seed_hint}", max_tokens=1200, temperature=0.2)
            else:
                parsed = self._chat(system, user, max_tokens=1200, temperature=0.2)
            result = self._safe_json(parsed)
            if isinstance(result, list):
                competitors = result
            elif isinstance(result, dict):
                competitors = result.get('competitors', result.get('data', []))
        except Exception as exc:
            logger.warning("discover_competitors failed: %s", exc)

        cleaned = []
        brand_lower = brand_name.lower()
        seen_names = set()
        for comp in competitors:
            if not isinstance(comp, dict):
                continue
            name = comp.get('name', '').strip()
            ctype = comp.get('type', 'primary')
            if ctype not in ('primary', 'substitute', 'generic'):
                ctype = 'primary'
            name_lower = name.lower()
            if name and name_lower != brand_lower and len(name) > 1 and name_lower not in seen_names:
                seen_names.add(name_lower)
                cleaned.append({
                    "name": name, "type": ctype,
                    "description": comp.get('description', ''),
                    "overlap_area": comp.get('overlap_area', ''),
                })
        if seed_competitors:
            for sc in seed_competitors:
                if sc.lower() not in seen_names and sc.lower() != brand_lower:
                    cleaned.append({"name": sc, "type": "primary", "description": "User-provided", "overlap_area": specific_category})
        if not cleaned:
            cleaned = self._fallback_competitors(brand_name, specific_category)
        if decision_space:
            for comp in cleaned:
                CompetitorContext.objects.update_or_create(
                    decision_space=decision_space, name=comp['name'],
                    defaults={'competitor_type': comp['type'], 'metadata': {'description': comp.get('description', ''), 'overlap_area': comp.get('overlap_area', '')}},
                )
        return cleaned

    @staticmethod
    def _fallback_competitors(brand_name, specific_category):
        return [
            {"name": "Generic competitor A", "type": "primary"},
            {"name": "Generic competitor B", "type": "substitute"},
        ]

    # ═══════════════════════════════════════════════════════════════════════
    # PHASE 2 — Market-Scoped Prompt Generation
    # ═══════════════════════════════════════════════════════════════════════

    def _get_market_system_prompt(self, target_market: str) -> str:
        """Return the appropriate system prompt for the target market (Improvement #2)."""
        return _B2B_SYSTEM_PROMPT if target_market == 'B2B' else _B2C_SYSTEM_PROMPT

    def _get_market_personas(self, target_market: str, specific_category: str, primary_audience: str = '') -> List[str]:
        """Return market-appropriate personas with emotional context for the category.

        Rich 2-3 sentence personas that include emotional state, specific concerns,
        and experience level — so the LLM actually role-plays them instead of
        generating generic queries.
        """
        if target_market == 'B2B':
            return [
                f"A procurement manager under pressure to find the right {specific_category} vendor before Q-end. They've been burned by a bad vendor before and now triple-check everything. They write precise, skeptical queries.",
                f"A department head who just got budget approval for {specific_category} and is excited but overwhelmed by options. They ask broad questions trying to narrow down quickly.",
                f"A technical lead evaluating {specific_category} solutions who cares deeply about integration and uptime. They've read the docs and now want real-world answers. Their queries are specific and sometimes reference technical requirements.",
                f"A CFO who's been asked to sign off on a {specific_category} purchase and wants to understand ROI fast. They type short, pointed questions about cost, risk, and payback period.",
            ]
        return [
            f"A first-time buyer who's overwhelmed by options in {specific_category}. They've been reading reviews for days and still can't decide. They type messy, impatient queries.",
            f"A repeat buyer in {specific_category} who had a bad experience with their last purchase and is now skeptical of all brands. They ask pointed, suspicious questions.",
            f"Someone's friend told them about {specific_category} and they're curious but skeptical. They ask basic questions mixed with 'is this even worth it' energy.",
            f"A deal-hunter comparing {specific_category} options who cares mostly about value. They type quick comparison queries and half-sentences.",
        ]

    # ═══════════════════════════════════════════════════════════════════════
    # V4 SIMPLE TEMPLATE HELPERS
    # ═══════════════════════════════════════════════════════════════════════

    @classmethod
    def _classify_role(cls, prompt_text: str) -> str:
        """
        Classify a prompt into canonical / exploratory / stress post-hoc.

        Rules:
          stress:       contains panic/fear/urgent words AND ≤30 words
          canonical:    12-22 words, ≤1 intent, no emotional language
          exploratory:  everything else
        """
        words = prompt_text.split()
        word_count = len(words)
        text_lower = prompt_text.lower()
        words_lower = {w.strip('.,!?;:-"\'').lower() for w in words}

        # 1. Stress: panic/fear/urgent words
        #    Strong indicators (panic, terrified, emergency) trigger alone.
        #    Weak indicators (help, wrong, broke) require 2+ matches.
        #    Stress phrases always trigger.
        #    Gate at 45 words (not 30) because brand_specific prompts include
        #    long product names like "ClayCo Ginseng & Bakuchiol Brightening
        #    Under‑Eye Cream" that eat 8+ words of budget.
        if word_count <= 45:
            strong_hits = words_lower & _STRESS_STRONG
            if strong_hits:
                return 'stress'
            weak_hits = words_lower & _STRESS_WEAK
            if len(weak_hits) >= 2:
                return 'stress'
            if any(p in text_lower for p in _STRESS_PHRASES):
                return 'stress'

        # 2. Canonical: single intent, neutral tone
        #    Upper word limit is 35 (not 22) because brand_specific prompts
        #    include product names that add 8-12 words (e.g., "ClayCo Anti-Ageing
        #    Miracle Mushroom Water Cream with Retinal & Copper Peptide").
        emotion_overlap = words_lower & cls._EMOTION_WORDS
        intents_matched = 0
        for _intent, patterns in cls._INTENT_KEYWORDS:
            for pattern in patterns:
                if '.*' in pattern:
                    if re.search(pattern, text_lower):
                        intents_matched += 1
                        break
                elif pattern in text_lower:
                    intents_matched += 1
                    break

        if 8 <= word_count <= 35 and intents_matched <= 1 and not emotion_overlap:
            return 'canonical'

        # 3. Everything else
        return 'exploratory'

    @staticmethod
    def _sanitize_dimensions(
        dimensions: List[Dict[str, str]],
        brand_name: str,
        products: List[str],
        competitors: Optional[List[Dict[str, str]]] = None,
    ) -> List[Dict[str, str]]:
        """
        Strip brand name, product SKU names, and competitor names from
        dimension names and descriptions so they can be safely injected
        into generic / brand_aware prompts without leaking specifics.

        Strategy:
          1. Build a set of case-insensitive patterns (brand, each product
             name, competitor names).
          2. Replace each match with a category-generic phrase.
          3. Clean up artifacts (double spaces, orphaned punctuation).
        """
        # ── Build replacement patterns (longest first to avoid partial matches) ──
        replacements: List[Tuple[re.Pattern, str]] = []

        # Brand name (case-insensitive, word-boundary)
        if brand_name:
            replacements.append((
                re.compile(re.escape(brand_name), re.IGNORECASE),
                'the brand',
            ))
            # Also match possessive forms: "ClayCo's" → "the brand's"
            replacements.append((
                re.compile(re.escape(brand_name) + r"[''']s", re.IGNORECASE),
                "the brand's",
            ))

        # Product names — replace full product name first, then distinctive
        # sub-phrases (3+ word ngrams), so "Matcha Enzyme Scrub with AHA & BHA"
        # is caught as a whole, and "Matcha Enzyme Scrub" is caught if the full
        # name doesn't appear.
        product_patterns: List[Tuple[str, re.Pattern]] = []
        for prod in products:
            # Full product name
            product_patterns.append((prod, re.compile(re.escape(prod), re.IGNORECASE)))
            # Also extract distinctive sub-phrases (2-5 word windows)
            cleaned = re.sub(r'[^\w\s]', ' ', prod)
            words = [w for w in cleaned.split() if len(w) > 1]
            for n in (5, 4, 3, 2):
                for i in range(len(words) - n + 1):
                    phrase = ' '.join(words[i:i + n])
                    # Skip 2-word pairs that are too generic
                    # (e.g. "with AHA", "SPF 50") — require both words > 3 chars
                    if n == 2 and any(len(w) <= 3 for w in words[i:i + n]):
                        continue
                    product_patterns.append((
                        phrase,
                        re.compile(re.escape(phrase), re.IGNORECASE),
                    ))

        # Sort by length descending (longest patterns first)
        product_patterns.sort(key=lambda x: len(x[0]), reverse=True)
        for _text, pat in product_patterns:
            replacements.append((pat, 'comparable products'))

        # Competitor names
        comp_names = [
            c['name'] for c in (competitors or [])
            if c.get('name', '').lower() != brand_name.lower()
        ]
        for cname in comp_names:
            if cname:
                replacements.append((
                    re.compile(re.escape(cname), re.IGNORECASE),
                    'competing brands',
                ))

        # ── Apply replacements to each dimension ──
        sanitized: List[Dict[str, str]] = []
        for d in dimensions:
            name = d.get('name', '')
            desc = d.get('description', '')

            for pat, repl in replacements:
                name = pat.sub(repl, name)
                desc = pat.sub(repl, desc)

            # Clean up artifacts: repeated replacements, double spaces
            for text_attr in ('name', 'desc'):
                val = name if text_attr == 'name' else desc
                # "comparable products/comparable products" → "comparable products"
                val = re.sub(r'(comparable products)(?:\s*/\s*|\s+and\s+|\s*,\s*)\1', r'\1', val)
                val = re.sub(r'(competing brands)(?:\s*/\s*|\s+and\s+|\s*,\s*)\1', r'\1', val)
                val = re.sub(r'(the brand)(?:\s*/\s*|\s+and\s+|\s*,\s*)\1', r'\1', val)
                # Collapse multiple spaces
                val = re.sub(r' {2,}', ' ', val).strip()
                if text_attr == 'name':
                    name = val
                else:
                    desc = val

            sanitized.append({**d, 'name': name, 'description': desc})

        return sanitized

    def _build_generation_prompts(
        self,
        prompt_type: str,
        target_market: str,
        specific_category: str,
        brand_name: str,
        brand_location: str,
        n_prompts: int,
        stage_name: str,
        stage_description: str,
        dimensions: List[Dict[str, str]],
        brand_context: Optional[Dict[str, Any]] = None,
        competitors: Optional[List[Dict[str, str]]] = None,
        comparison_instructions: str = '',
    ) -> Tuple[str, str]:
        """
        Build (system_prompt, user_prompt) for prompt generation.

        Three templates — one per prompt_type:
          generic:        no brand info at all, category-level dimensions
          brand_aware:    knows brands exist, comparison-shopping intent
          brand_specific: full brand context with products + competitors

        Uses CSV output (dimension, text) for tight one-liner prompts.

        Key safeguards:
          - generic / brand_aware: dimension names only (no descriptions)
            to prevent product-specific detail leakage.
          - Stage descriptions stripped of brand/product/competitor references.
          - Stress instructions only appear in brand_specific.
        """
        location = brand_location.split(',')[0].strip() if brand_location else ''
        loc_suffix = f' in {location}' if location else ''

        # ── Dimensions for the prompt ──
        products = (brand_context or {}).get('products', [])
        if prompt_type in ('generic', 'brand_aware'):
            # For generic/brand_aware: use dimension NAMES only (no descriptions).
            # Descriptions contain product-specific details that produce
            # nonsensical text when sanitized (e.g. "comparable products occlusivity").
            # The LLM can infer what each dimension means from the name + stage context.
            dim_formatted = '\n'.join(f'- {d["name"]}' for d in dimensions)
        else:
            dim_formatted = '\n'.join(
                f'- {d["name"]}: {d.get("description", "N/A")}' for d in dimensions
            )

        # ── Stage phrase ──
        # For generic/brand_aware: use stage name ONLY (no description).
        # Stage descriptions are inherently brand-specific ("Introduce ClayCo",
        # "the brand SKUs") and produce awkward text when sanitized.
        stage_phrase = f'the "{stage_name}" phase of their buying journey'
        if prompt_type == 'brand_specific' and stage_description:
            stage_phrase += f' — {stage_description}'

        comp_block = comparison_instructions if comparison_instructions else ''

        # ── Inject 2-3 personas into the system prompt ──
        personas = self._get_market_personas(target_market, specific_category)
        persona_block = '\n'.join(f'• {p}' for p in personas[:3])

        # ── Output format instruction (pipe-delimited) ──
        dim_names_list = ', '.join(f'"{d["name"]}"' for d in dimensions)
        output_fmt = (
            f'Return each prompt as: dimension | prompt text\n'
            f'Use a pipe character (|) to separate dimension from prompt.\n'
            f'Use these exact dimension names: {dim_names_list}\n'
            f'One line per prompt. No numbering, no bullets, no quotes around the whole line.'
        )

        # ── Natural writing brief ──
        writing_brief = (
            'Write prompts that real people would type into ChatGPT. Think of actual searches you\'d do.\n'
            'Some should be questions, some commands ("compare X"), some half-sentences ("best X for...").\n'
            'Vary the tone: some confident, some nervous, some impatient, some detailed.\n'
            'Mix short (5-8 words) and longer (15-25 words) prompts.\n'
            'No two prompts should ask the same thing.'
        )

        if prompt_type == 'generic':
            system = (
                f'You are writing prompts as if you are several different real people researching '
                f'{specific_category}{loc_suffix}. Channel these personas:\n\n'
                f'{persona_block}\n\n'
                f'Write exactly what each person would type — casual, specific, sometimes messy.'
            )
            user = (
                f'Generate {n_prompts} prompts that someone would type into '
                f'ChatGPT when they don\'t know any brands yet.\n\n'
                f'They are in {stage_phrase}\n\n'
                f'They care about:\n{dim_formatted}\n\n'
                f'{writing_brief}\n'
                f'They have NEVER heard of any specific brand — do NOT mention any brand name.\n'
                f'These are pure category-level questions: "best sunscreen for oily skin", '
                f'"how to pick a moisturizer", NOT "which brand makes...".\n'
                f'{comp_block}\n'
                f'{output_fmt}'
            )

        elif prompt_type == 'brand_aware':
            system = (
                f'You are writing prompts as if you are several different real people who are '
                f'actively comparison-shopping for {specific_category}{loc_suffix}. '
                f'They know multiple brands exist and want to evaluate them. '
                f'Channel these personas:\n\n'
                f'{persona_block}\n\n'
                f'These people are in EVALUATION mode — they want rankings, ratings, '
                f'comparisons, and "which brand" answers. Write what they\'d actually type.'
            )
            user = (
                f'Generate {n_prompts} prompts that a comparison-shopper would type into '
                f'ChatGPT when they know brands exist and want help choosing.\n\n'
                f'They are in {stage_phrase}\n\n'
                f'They care about:\n{dim_formatted}\n\n'
                f'{writing_brief}\n'
                f'KEY DIFFERENCE from generic: these prompts show BRAND AWARENESS.\n'
                f'They use phrases like "which brand", "best brand for", "top rated brands", '
                f'"brand comparison", "trusted brands", "brand recommendations".\n'
                f'But they NEVER mention a specific brand by name.\n'
                f'{comp_block}\n'
                f'{output_fmt}'
            )

        else:  # brand_specific
            comp_names = [
                c['name'] for c in (competitors or [])
                if c.get('name', '').lower() != brand_name.lower()
            ][:6]
            products_str = ', '.join(products[:6]) if products else 'N/A'
            competitors_str = ', '.join(comp_names) if comp_names else 'other brands'

            system = (
                f'You are writing prompts as if you are several different real people who have heard of '
                f'{brand_name} and are researching whether it\'s the right choice. '
                f'Channel these personas:\n\n'
                f'{persona_block}\n\n'
                f'Write exactly what each person would type — casual, specific, sometimes messy.'
            )
            user = (
                f'Generate {n_prompts} prompts that someone would type into '
                f'ChatGPT specifically about {brand_name}.\n\n'
                f'They are in {stage_phrase}\n\n'
                f'They care about:\n{dim_formatted}\n\n'
                f'What they know about {brand_name}:\n'
                f'- Products: {products_str}\n'
                f'- Competitors they might compare against: {competitors_str}\n\n'
                f'{writing_brief}\n'
                f'Every prompt MUST mention "{brand_name}" by name.\n'
                f'Some should compare {brand_name} against a competitor.\n'
                f'Include 2-3 worried/panicked prompts (scared buyer, something went wrong, urgent).\n'
                f'CRITICAL: These are CONSUMER prompts, not marketing briefs. No one types '
                f'"reel script", "ad copy", "pop-up outline", "visual direction", "influencer demo", '
                f'or "content strategy" into ChatGPT. They type things like "does {brand_name} work '
                f'on dark skin" or "where can I see {brand_name} reviews".\n'
                f'{comp_block}\n'
                f'{output_fmt}'
            )

        return system, user

    def _generate_web_flavor_prompts(
        self,
        stage_name: str,
        stage_description: str,
        dimensions: List[Dict[str, str]],
        specific_category: str,
        brand_name: str,
        brand_location: str,
        target_market: str,
    ) -> Dict[str, List[str]]:
        """
        Generate 5 extra "web-flavor" prompts per stage that mimic the style
        of Google People Also Ask, Reddit threads, and forum questions.

        Called once per stage for the generic prompt type only. The LLM
        already knows what real-world queries look like for most consumer
        categories — this gets the diversity benefit of web-sourced prompts
        without external scraping infrastructure or parsing nightmares.

        Returns {dimension_name: [prompt_texts]}.
        """
        location = brand_location.split(',')[0].strip() if brand_location else ''
        buyer_persona = 'consumer' if target_market == 'B2C' else 'procurement manager'
        loc_phrase = f' in {location}' if location else ''

        # Use dimension names only (no descriptions — prevents product leakage)
        dim_list = '\n'.join(f'- {d["name"]}' for d in dimensions)

        # Web-flavor is generic-only — use stage name without description
        # (stage descriptions contain brand-specific references)
        stage_phrase = stage_name

        system = (
            f'You are a real {buyer_persona}{loc_phrase}. '
            f'You just searched Google for "{specific_category}" and saw '
            f'autocomplete suggestions, People Also Ask boxes, and Reddit threads.'
        )
        user = (
            f'Based on what real people ask about {specific_category} online, '
            f'generate 5 additional prompts someone would type into ChatGPT.\n\n'
            f'They are in the "{stage_phrase}" phase.\n\n'
            f'Relevant topics:\n{dim_list}\n\n'
            f'Rules:\n'
            f'- These should feel like questions you\'d find on Reddit or in '
            f'Google\'s People Also Ask — raw, specific, sometimes oddly phrased\n'
            f'- Do NOT mention any brand name\n'
            f'- Each prompt maps to one of the topics above\n'
            f'- No overlap with typical polished marketing queries\n\n'
            f'Return each prompt as: topic | prompt text\n'
            f'Use a pipe character (|) to separate topic from prompt.\n'
            f'Use these exact topic names: {", ".join(d["name"] for d in dimensions)}\n'
            f'One line per prompt. No numbering, no bullets, no quotes.'
        )

        raw = self._chat(system, user, max_tokens=800, temperature=0.55)
        parsed = self._parse_generation_output(raw, dimensions)

        result: Dict[str, List[str]] = {d['name']: [] for d in dimensions}
        for dim_name, text in parsed:
            if dim_name in result:
                result[dim_name].append(text)

        total = sum(len(v) for v in result.values())
        logger.debug("Web-flavor raw parse: %d prompts for stage '%s'", total, stage_name)
        return result

    # ── Section / CSV / output parsing ───────────────────────────────────

    def _parse_section_output(
        self, raw_text: str, dimensions: List[Dict[str, str]],
    ) -> List[Tuple[str, str]]:
        """
        Parse section-based output where prompts are grouped under
        "## Dimension Name" headers. Returns list of (dimension_name, prompt_text).
        """
        # Build fuzzy dimension lookup
        dim_lookup: Dict[str, str] = {}
        for d in dimensions:
            name = d['name']
            dim_lookup[name.lower().strip()] = name
            words = name.lower().split()
            if len(words) >= 2:
                dim_lookup[' '.join(words[:2])] = name

        results: List[Tuple[str, str]] = []
        current_dim: Optional[str] = None

        for line in raw_text.strip().split('\n'):
            line = line.strip()
            if not line:
                continue

            # Check for section header: ## Dimension Name or # Dimension Name
            header_match = re.match(r'^#{1,3}\s+(.+)$', line)
            if header_match:
                header_text = header_match.group(1).strip()
                matched = self._match_dimension_name(header_text, dim_lookup)
                if matched:
                    current_dim = matched
                continue

            if current_dim is None:
                continue

            # Clean the line: strip numbering, bullets, quotes
            cleaned = re.sub(r'^[\d\.\)\-\*•]+\s*', '', line).strip()
            cleaned = cleaned.strip('"').strip("'").strip('\u201c').strip('\u201d')
            if cleaned and len(cleaned) >= 12:
                results.append((current_dim, cleaned))

        return results

    def _parse_generation_output(
        self, raw_text: str, dimensions: List[Dict[str, str]],
    ) -> List[Tuple[str, str]]:
        """Parse LLM output — CSV preferred, section fallback, JSON fallback, plain-text last resort."""
        # 1. Try CSV (preferred — tight one-liner format)
        csv_results = self._parse_csv_prompts(raw_text, dimensions)
        if len(csv_results) >= 3:
            return csv_results

        # 2. Try section format (## Dimension Name headers) as fallback
        section_results = self._parse_section_output(raw_text, dimensions)
        if len(section_results) >= 3:
            return section_results

        # 3. Fallback: try JSON (LLM sometimes ignores format instruction)
        try:
            data = self._safe_json(raw_text)
            if isinstance(data, dict) and data:
                results: List[Tuple[str, str]] = []
                for d in dimensions:
                    dim_data = data.get(d['name'], [])
                    if isinstance(dim_data, list):
                        for item in dim_data:
                            text = item.get('text', item) if isinstance(item, dict) else str(item)
                            if isinstance(text, str) and len(text) > 12:
                                results.append((d['name'], text))
                    elif isinstance(dim_data, dict):
                        for _role, prompts in dim_data.items():
                            if isinstance(prompts, list):
                                for item in prompts:
                                    text = item.get('text', item) if isinstance(item, dict) else str(item)
                                    if isinstance(text, str) and len(text) > 12:
                                        results.append((d['name'], text))
                if results:
                    return results
        except Exception:
            pass

        # 4. Last resort: extract lines, distribute round-robin
        lines = self._extract_lines(raw_text)
        if lines:
            dim_names = [d['name'] for d in dimensions]
            return [(dim_names[i % len(dim_names)], line) for i, line in enumerate(lines)]

        return []

    def _parse_csv_prompts(
        self, raw_text: str, dimensions: List[Dict[str, str]],
    ) -> List[Tuple[str, str]]:
        """Parse pipe-delimited output (dimension | text) from LLM response.

        Falls back to comma delimiter if no pipes found.
        """
        dim_lookup: Dict[str, str] = {}
        for d in dimensions:
            name = d['name']
            dim_lookup[name.lower()] = name
            # Shortened keys for fuzzy matching
            words = name.lower().split()
            if len(words) >= 2:
                dim_lookup[' '.join(words[:2])] = name

        results: List[Tuple[str, str]] = []

        # Detect delimiter: use pipe if present, else fall back to comma
        has_pipe = '|' in raw_text
        delimiter = '|' if has_pipe else ','

        for line in raw_text.strip().split('\n'):
            line = line.strip()
            if not line or line.lower().startswith('dimension') or line.lower().startswith('topic'):
                continue
            # Strip leading numbering / bullets
            line = re.sub(r'^[\d\.\)\-\*•]+\s*', '', line).strip()
            if not line or delimiter not in line:
                continue

            first_delim = line.index(delimiter)
            dim_part = line[:first_delim].strip().strip('"').strip("'")
            text_part = line[first_delim + 1:].strip().strip('"').strip("'")

            if len(text_part) < 12:
                continue

            matched = self._match_dimension_name(dim_part, dim_lookup)
            if matched:
                results.append((matched, text_part))
            else:
                logger.debug("Parse: no dimension match for '%s'", dim_part[:40])

        return results

    @staticmethod
    def _match_dimension_name(
        candidate: str, dim_lookup: Dict[str, str],
    ) -> Optional[str]:
        """Fuzzy-match a CSV dimension field to actual dimension names."""
        c_lower = candidate.lower().strip()

        # Exact
        if c_lower in dim_lookup:
            return dim_lookup[c_lower]

        # Substring
        for key, name in dim_lookup.items():
            if key in c_lower or c_lower in key:
                return name

        # Token overlap ≥50 %
        c_tokens = set(c_lower.split())
        best, best_name = 0.0, None
        for key, name in dim_lookup.items():
            k_tokens = set(key.split())
            if not k_tokens:
                continue
            overlap = len(c_tokens & k_tokens) / len(k_tokens)
            if overlap > best and overlap >= 0.5:
                best, best_name = overlap, name
        return best_name

    # ═══════════════════════════════════════════════════════════════════════
    # CONTEXT STRIPPING — prompt-type & role-aware context blocks
    # ═══════════════════════════════════════════════════════════════════════

    def _build_context_block(
        self,
        prompt_type: str,
        role: str,
        specific_category: str,
        brand_name: str,
        target_market: str,
        brand_context: Optional[Dict[str, Any]] = None,
        competitors: Optional[List[Dict[str, str]]] = None,
        brand_location: str = '',
        primary_audience: str = '',
        pricing_tier: str = '',
    ) -> str:
        """
        Build a context block tailored to prompt_type and role to prevent
        information leakage (e.g. product SKU names in generic prompts).

        prompt_type rules:
          generic      → category, market, city-only location, generalized concerns
          brand_aware  → above + generalized product categories, pricing tier
          brand_specific → everything

        role rules (further restrict within prompt_type):
          canonical    → category + dimension + stage only
          exploratory  → category + 1-2 concerns + location
          stress       → category + dimension only (lean)
        """
        bc = brand_context or {}
        products = bc.get('products', [])
        buyer_concerns = bc.get('buyer_concerns', [])
        brand_summary = bc.get('brand_summary', '')
        differentiators = bc.get('key_differentiators', [])
        competitor_names = [
            c['name'] for c in (competitors or [])
            if c.get('name', '').lower() != brand_name.lower()
        ][:6]

        # City-only extraction from brand_location
        city_only = brand_location.split(',')[0].strip() if brand_location else ''

        # Generalize product names → category term (e.g. "Organic A2 Cow Milk" → "organic dairy")
        generalized_products = [specific_category.lower()] if products else []

        # Generalize buyer concerns — replace brand name (and spelling variants) with "the brand"
        # Build a fuzzy pattern: match the brand name case-insensitively, and also match
        # any word containing the first 5+ chars of the brand name (catches "Akshayakalpa" for "Akshaykalpa")
        _brand_stems = [brand_name.lower()]
        if len(brand_name) >= 5:
            _brand_stems.append(brand_name[:5].lower())
        generalized_concerns = []
        for concern in buyer_concerns[:6]:
            cleaned = concern
            # Replace exact brand name (case-insensitive)
            cleaned = re.sub(re.escape(brand_name), 'the brand', cleaned, flags=re.I)
            # Replace any word that starts with the brand stem (catches spelling variants)
            if len(brand_name) >= 5:
                cleaned = re.sub(
                    r'\b' + re.escape(brand_name[:5]) + r'\w*',
                    'the brand', cleaned, flags=re.I
                )
            # Also strip exact product names
            for prod in products:
                cleaned = cleaned.replace(prod, specific_category)
            generalized_concerns.append(cleaned)

        lines = []

        if prompt_type == 'generic':
            lines.append(f"- Category: {specific_category} | Market: {target_market}")
            if city_only:
                lines.append(f"- Location: {city_only}")
            # Role-based restriction
            if role == 'canonical':
                pass  # category + dimension only (dimension added by caller)
            elif role == 'exploratory' and generalized_concerns:
                lines.append(f"- Buyer concerns: {', '.join(generalized_concerns[:2])}")
            # stress: lean, no extra context

        elif prompt_type == 'brand_aware':
            lines.append(f"- Category: {specific_category} | Market: {target_market}")
            if city_only:
                lines.append(f"- Location: {city_only}")
            if pricing_tier:
                lines.append(f"- Pricing: {pricing_tier}")
            if role == 'canonical':
                pass  # category + dimension only
            elif role == 'exploratory':
                if generalized_products:
                    lines.append(f"- Product categories: {', '.join(generalized_products[:3])}")
                if generalized_concerns:
                    lines.append(f"- Buyer concerns: {', '.join(generalized_concerns[:2])}")
            # stress: lean

        else:  # brand_specific — full context
            lines.append(f"- Brand: {brand_name} | Category: {specific_category} | Market: {target_market}")
            if products:
                lines.append(f"- Products/Services: {', '.join(products[:6])}")
            if competitor_names:
                lines.append(f"- Competitors: {', '.join(competitor_names)}")
            if buyer_concerns:
                lines.append(f"- Buyer concerns: {', '.join(buyer_concerns[:6])}")
            if brand_location:
                lines.append(f"- Location: {brand_location}")
            if primary_audience:
                lines.append(f"- Target audience: {primary_audience}")
            if pricing_tier:
                lines.append(f"- Pricing: {pricing_tier}")
            if differentiators:
                lines.append(f"- Key differentiators: {', '.join(differentiators[:4])}")
            if brand_summary:
                lines.append(f"- Summary: {brand_summary[:200]}")

        return '\n'.join(lines)

    @staticmethod
    def _extract_product_phrases(products: List[str]) -> List[str]:
        """
        Extract distinctive 2-3 word phrases from product names for
        safety-net filtering of generic prompts.
        E.g. "Organic A2 Cow Milk — Full Cream" → ["full cream", "a2 cow", "cow milk"]
        """
        phrases = set()
        for product in products:
            # Normalize: strip punctuation, lowercase
            cleaned = re.sub(r'[^\w\s]', ' ', product.lower())
            words = [w for w in cleaned.split() if len(w) > 1]
            # Generate 2-word and 3-word ngrams
            for n in (2, 3):
                for i in range(len(words) - n + 1):
                    phrase = ' '.join(words[i:i + n])
                    # Skip very generic phrases
                    generic = {'the brand', 'our product', 'per pack', 'ml pack', 'per litre'}
                    if phrase not in generic:
                        phrases.add(phrase)
        return list(phrases)

    def generate_decision_prompts(
        self, dimension_name: str, stage_name: str, specific_category: str,
        brand_name: str, count: int = 8, prompt_type: str = 'generic',
        target_market: str = 'B2C',
        brand_context: Optional[Dict[str, Any]] = None,
        competitors: Optional[List[Dict[str, str]]] = None,
        dimension_description: str = '', brand_location: str = '',
        primary_audience: str = '', pricing_tier: str = '',
    ) -> List[str]:
        """
        Generate high-quality, market-scoped decision prompts.
        Uses market-specific system prompts and personas (Improvement #2).
        """
        if not self._has_api_key:
            return self._fallback_prompts(dimension_name, stage_name, specific_category, brand_name, count, prompt_type, target_market)

        competitor_names = [c['name'] for c in (competitors or []) if c.get('name', '').lower() != brand_name.lower()][:6]
        products = (brand_context or {}).get('products', [])
        personas = self._get_market_personas(target_market, specific_category, primary_audience)

        # Type-specific rules
        if prompt_type == 'generic':
            type_rules = "• Do NOT mention any brand name.\n• Prompts sound like someone exploring the category."
        elif prompt_type == 'brand_aware':
            type_rules = (
                f"• Prompts should suggest the user knows branded options exist and is evaluating "
                f"the '{specific_category}' category with purchase intent, but hasn't committed to a specific brand.\n"
                f"• Use phrases like 'which brands', 'top rated brands', 'best brands for', 'brand comparison'.\n"
                f"• Do NOT mention specific brand names by name."
            )
        else:
            type_rules = (
                f"• MUST mention \"{brand_name}\" by name in every prompt.\n"
                f"• May compare against: {', '.join(competitor_names) if competitor_names else 'other brands'}."
            )

        request_count = min(count * 2, 20)

        # Market-scoped system prompt (Improvement #2)
        system_prompt = self._get_market_system_prompt(target_market)

        # Context-stripped block (prevents SKU leakage in generic/brand_aware)
        context_block = self._build_context_block(
            prompt_type=prompt_type, role='exploratory',
            specific_category=specific_category, brand_name=brand_name,
            target_market=target_market, brand_context=brand_context,
            competitors=competitors, brand_location=brand_location,
            primary_audience=primary_audience, pricing_tier=pricing_tier,
        )

        user_prompt = f"""CONTEXT:
{context_block}
- Decision stage: {stage_name}
- Dimension: {dimension_name} ({dimension_description or 'N/A'})

PERSONAS:
{chr(10).join(f'  - {p}' for p in personas)}

PROMPT TYPE RULES:
{type_rules}

CRITICAL: Generate exactly {request_count} diverse prompts SPECIFIC to the "{dimension_name}" dimension.
- Each prompt must directly relate to {dimension_name}, not generic category questions.
- Each prompt from a different angle, persona, or concern. No two prompts should ask the same thing differently.
- One per line, no numbering.
"""

        try:
            raw = self._chat(system_prompt, user_prompt, max_tokens=1500, temperature=0.55)
            raw_prompts = self._extract_lines(raw)
            filtered = self._filter_prompts(raw_prompts, dimension_name, brand_name, prompt_type, products=products)
            return filtered[:count] if filtered else raw_prompts[:count]
        except Exception as exc:
            logger.warning("generate_decision_prompts failed: %s", exc)
            return self._fallback_prompts(dimension_name, stage_name, specific_category, brand_name, count, prompt_type, target_market)

    # ═══════════════════════════════════════════════════════════════════════
    # BATCH GENERATION — one call per stage (Improvement #7)
    # ═══════════════════════════════════════════════════════════════════════

    def generate_stage_prompts_batch(
        self, stage_name: str, dimensions: List[Dict[str, str]],
        specific_category: str, brand_name: str,
        prompt_type: str = 'generic', target_market: str = 'B2C',
        brand_context: Optional[Dict[str, Any]] = None,
        competitors: Optional[List[Dict[str, str]]] = None,
        prompts_per_dimension: int = 8,
        brand_location: str = '', primary_audience: str = '', pricing_tier: str = '',
    ) -> Dict[str, List[str]]:
        """
        Batch generation: generate prompts for ALL dimensions in a stage in ONE API call.
        Returns {dimension_name: [prompt_texts]}.
        This cuts API costs ~60-70% vs one call per dimension (Improvement #7).
        """
        if not self._has_api_key:
            return {
                d['name']: self._fallback_prompts(d['name'], stage_name, specific_category, brand_name, prompts_per_dimension, prompt_type, target_market)
                for d in dimensions
            }

        competitor_names = [c['name'] for c in (competitors or []) if c.get('name', '').lower() != brand_name.lower()][:6]
        products = (brand_context or {}).get('products', [])
        personas = self._get_market_personas(target_market, specific_category, primary_audience)

        if prompt_type == 'generic':
            type_rules = "Do NOT mention any brand name."
        elif prompt_type == 'brand_aware':
            type_rules = (
                f"Prompts should suggest the user knows branded options exist and is evaluating "
                f"'{specific_category}' with purchase intent, but hasn't committed to a specific brand. "
                f"Use phrases like 'which brands', 'top rated brands', 'best brands for'. "
                f"Do NOT mention specific brand names by name."
            )
        else:
            type_rules = f"MUST mention \"{brand_name}\" by name. May compare against: {', '.join(competitor_names) if competitor_names else 'other brands'}."

        dim_list = "\n".join(f"  {i+1}. {d['name']}: {d.get('description', 'N/A')}" for i, d in enumerate(dimensions))

        system_prompt = self._get_market_system_prompt(target_market)

        # Context-stripped block (prevents SKU leakage in generic/brand_aware)
        context_block = self._build_context_block(
            prompt_type=prompt_type, role='exploratory',
            specific_category=specific_category, brand_name=brand_name,
            target_market=target_market, brand_context=brand_context,
            competitors=competitors, brand_location=brand_location,
            primary_audience=primary_audience, pricing_tier=pricing_tier,
        )

        user_prompt = f"""CONTEXT:
{context_block}
- Stage: {stage_name}

DIMENSIONS IN THIS STAGE:
{dim_list}

PERSONAS: {', '.join(personas)}

PROMPT TYPE: {type_rules}

TASK: For EACH dimension above, generate {prompts_per_dimension} diverse prompts.

OUTPUT FORMAT — return valid JSON:
{{
  "Dimension Name 1": ["prompt 1", "prompt 2", ...],
  "Dimension Name 2": ["prompt 1", "prompt 2", ...],
  ...
}}

Use the exact dimension names as keys.
"""

        try:
            raw = self._chat(system_prompt, user_prompt, max_tokens=3000, temperature=0.55)
            data = self._safe_json(raw)
            if isinstance(data, dict) and data:
                result = {}
                for d in dimensions:
                    dim_prompts = data.get(d['name'], [])
                    if isinstance(dim_prompts, list):
                        cleaned = [p for p in dim_prompts if isinstance(p, str) and len(p) > 15]
                        filtered = self._filter_prompts(cleaned, d['name'], brand_name, prompt_type, products=products)
                        result[d['name']] = filtered[:prompts_per_dimension]
                    else:
                        result[d['name']] = []
                return result
        except Exception as exc:
            logger.warning("generate_stage_prompts_batch failed: %s — falling back to individual calls", exc)

        # Fallback: individual calls
        return {
            d['name']: self.generate_decision_prompts(
                d['name'], stage_name, specific_category, brand_name,
                prompts_per_dimension, prompt_type, target_market,
                brand_context=brand_context, competitors=competitors,
                dimension_description=d.get('description', ''),
            )
            for d in dimensions
        }

    # ═══════════════════════════════════════════════════════════════════════
    # PHASE 3 — Quality Filtering (improved)
    # ═══════════════════════════════════════════════════════════════════════

    def _filter_prompts(
        self, prompts: List[str], dimension_name: str, brand_name: str, prompt_type: str,
        products: Optional[List[str]] = None,
    ) -> List[str]:
        """
        Relaxed quality gate — keeps only essential filters:
        - Brand-mention rules (generic must not mention brand, brand_specific must)
        - Product SKU leakage safety net for generic prompts
        - Dedup with raised threshold (0.60)
        - Min length 12 chars (real queries can be short)
        """
        brand_lower = brand_name.lower()
        _first = brand_lower.split()[0]
        brand_first_word = _first if len(_first) > 4 else None
        accepted: List[str] = []

        # Product phrase extraction for generic safety net
        product_phrases = []
        if prompt_type == 'generic' and products:
            product_phrases = self._extract_product_phrases(products)

        for p in prompts:
            p_lower = p.lower().strip()
            if len(p) < 12:
                continue
            # Brand-mention rules
            if prompt_type == 'brand_specific':
                if brand_lower not in p_lower and not (brand_first_word and brand_first_word in p_lower):
                    continue
            if prompt_type == 'generic':
                if brand_lower in p_lower or (brand_first_word and brand_first_word in p_lower.split()):
                    continue
                # Safety net: reject generic prompts containing product SKU phrases
                if product_phrases and any(phrase in p_lower for phrase in product_phrases):
                    logger.debug("Product name leaked into generic prompt: %s", p[:60])
                    continue
            # Reject prompts requesting external resources AI can't deliver
            # (curate 10 videos, list 5 links, show me 3 reviews with URLs)
            if self._requests_external_resources(p_lower):
                logger.debug("External resource request filtered: %s", p[:60])
                continue
            # Dedup with raised threshold (less aggressive)
            if self._is_duplicate(p, accepted, threshold=0.60):
                continue
            accepted.append(p)
        return accepted

    _EXTERNAL_RESOURCE_RE = re.compile(
        r'(?:curate|list|show me|give me|find|link|compile)\s+(?:\d+\s+)?'
        r'(?:video|link|url|testimonial|quote|review|article|blog|clip|reel|post)',
        re.IGNORECASE,
    )
    _EXTERNAL_RESOURCE_PHRASES = [
        'include links', 'include urls', 'with links', 'with urls',
        'share links', 'share urls', 'provide links', 'provide urls',
        'curate ', 'curated ',
    ]

    @classmethod
    def _requests_external_resources(cls, text_lower: str) -> bool:
        """Reject prompts that ask for specific counts of external resources.
        AI can't curate videos, link to forums, or provide real URLs —
        these produce refusals or hallucinated links, not useful signal.
        """
        if cls._EXTERNAL_RESOURCE_RE.search(text_lower):
            return True
        return any(phrase in text_lower for phrase in cls._EXTERNAL_RESOURCE_PHRASES)

    @staticmethod
    def _normalize_tokens(text: str) -> set:
        """Normalize text for dedup: lowercase, strip punctuation, remove stop words (Improvement #5)."""
        tokens = re.sub(r'[^\w\s]', '', text.lower()).split()
        return {t for t in tokens if t not in _STOP_WORDS and len(t) > 1}

    @classmethod
    def _is_duplicate(cls, candidate: str, accepted: List[str], threshold: float = 0.60) -> bool:
        """Improved token-overlap dedup with normalization (Improvement #5)."""
        c_tokens = cls._normalize_tokens(candidate)
        if not c_tokens:
            return False
        for existing in accepted:
            e_tokens = cls._normalize_tokens(existing)
            if not e_tokens:
                continue
            overlap = len(c_tokens & e_tokens) / min(len(c_tokens), len(e_tokens))
            if overlap >= threshold:
                return True
        return False

    # ═══════════════════════════════════════════════════════════════════════
    # NATURALNESS SCORING — DETERMINISTIC PASS-THROUGH
    # ═══════════════════════════════════════════════════════════════════════

    def score_naturalness(self, prompts: List[str], target_market: str = 'B2C') -> List[Dict[str, Any]]:
        """
        Deterministic pass-through — all prompts are accepted.

        LLM-based naturalness scoring was removed because the same model
        family (GPT-4o/5) that generates prompts was also grading them,
        making it a self-grading loop.  The deterministic quality gates
        (_filter_prompts, check_cross_contamination, dedup) are sufficient.

        Returns list of {text, naturalness_score} with score=10 for all
        prompts so that downstream callers that check >= 7 still work.
        """
        if not prompts:
            return []
        return [{'text': p, 'naturalness_score': 10} for p in prompts]

    # ═══════════════════════════════════════════════════════════════════════
    # CATEGORY RELEVANCE FILTER (for web-discovered prompts)
    # ═══════════════════════════════════════════════════════════════════════

    def _filter_category_relevance(self, prompts: List[str], category: str) -> List[str]:
        """
        Filter prompts by category relevance via a cheap LLM call.
        Catches garbage like 'reviews milk drops brightening serum' that sounds
        natural but is about a completely different product category.
        Falls back to keyword matching if LLM unavailable.
        """
        if not prompts:
            return []

        if not self._has_api_key:
            return self._keyword_category_filter(prompts, category)

        try:
            numbered = "\n".join(f"{i+1}. {p}" for i, p in enumerate(prompts))
            system = (
                f"For each query below, answer YES if it is genuinely about {category}, "
                f"NO if it is about a different product or topic.\n"
                "Return ONLY a JSON array of booleans (true/false), one per query, in order."
            )
            user = f"Queries:\n{numbered}"
            raw = self._chat(system, user, max_tokens=300, temperature=0.1)
            results = self._safe_json(raw)

            if isinstance(results, list) and len(results) == len(prompts):
                return [p for p, relevant in zip(prompts, results) if relevant is True]
            else:
                logger.warning("Category relevance filter: expected %d bools, got %s — falling back",
                               len(prompts), len(results) if isinstance(results, list) else type(results))
                return self._keyword_category_filter(prompts, category)
        except Exception as exc:
            logger.warning("_filter_category_relevance failed: %s — falling back to keywords", exc)
            return self._keyword_category_filter(prompts, category)

    @staticmethod
    def _keyword_category_filter(prompts: List[str], category: str) -> List[str]:
        """Fallback: prompt must contain at least one category-related keyword."""
        # Extract keywords from category name + common variants
        cat_words = set(re.sub(r'[^\w\s]', '', category.lower()).split())
        # Remove very generic words
        cat_words -= {'and', 'or', 'the', 'for', 'of', 'in', 'a', 'an'}
        if not cat_words:
            return prompts  # Can't filter without keywords
        return [p for p in prompts if any(w in p.lower() for w in cat_words)]

    # ═══════════════════════════════════════════════════════════════════════
    # CROSS-CONTAMINATION QUALITY GATE (Improvement #6)
    # ═══════════════════════════════════════════════════════════════════════

    @staticmethod
    def check_cross_contamination(
        prompts: List[str], prompt_type: str, target_market: str, brand_name: str,
    ) -> List[str]:
        """
        Reject prompts that violate market/type boundaries:
        - B2C prompts shouldn't sound corporate/procurement-like
        - B2B prompts shouldn't sound emotional/personal
        - Generic prompts shouldn't mention any brand
        - Brand-specific prompts must mention the brand
        """
        brand_lower = brand_name.lower()
        brand_first = brand_lower.split()[0]
        accepted = []

        for p in prompts:
            p_lower = p.lower()

            # Check B2C prompt doesn't sound B2B (relaxed: require 2+ matches)
            if target_market == 'B2C':
                b2b_matches = sum(1 for pat in _B2B_SMELL_PATTERNS if pat.search(p))
                if b2b_matches >= 2:
                    logger.debug("Cross-contamination (B2B smell in B2C): %s", p[:60])
                    continue

            # Check B2B prompt doesn't sound B2C/emotional (relaxed: require 2+ matches)
            if target_market == 'B2B':
                b2c_matches = sum(1 for pat in _B2C_SMELL_PATTERNS if pat.search(p))
                if b2c_matches >= 2:
                    logger.debug("Cross-contamination (B2C smell in B2B): %s", p[:60])
                    continue

            # Generic prompts must NOT mention brand
            if prompt_type == 'generic':
                if brand_lower in p_lower or brand_first in p_lower.split():
                    logger.debug("Cross-contamination (brand in generic): %s", p[:60])
                    continue

            # Brand-specific prompts MUST mention brand
            if prompt_type == 'brand_specific':
                if brand_lower not in p_lower and brand_first not in p_lower:
                    logger.debug("Cross-contamination (no brand in brand_specific): %s", p[:60])
                    continue

            accepted.append(p)
        return accepted

    # ═══════════════════════════════════════════════════════════════════════
    # V4 SIMPLE TEMPLATE BATCH: One focused call per (stage, prompt_type)
    # ═══════════════════════════════════════════════════════════════════════

    def generate_stratified_stage_batch(
        self, stage_name: str, dimensions: List[Dict[str, str]],
        specific_category: str, brand_name: str,
        prompt_type: str = 'generic', target_market: str = 'B2C',
        brand_context: Optional[Dict[str, Any]] = None,
        competitors: Optional[List[Dict[str, str]]] = None,
        canonical_per_dim: int = 3, exploratory_per_dim: int = 2, stress_per_dim: int = 1,
        brand_location: str = '', primary_audience: str = '', pricing_tier: str = '',
        brand: Optional[Any] = None,
        stage_description: str = '',
    ) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
        """
        V6 simple-template generation for all dimensions in a stage.

        One short persona-based system prompt + one user prompt requesting
        CSV output (dimension, text). Roles (canonical / exploratory / stress)
        are classified **post-hoc** deterministically instead of asking the
        LLM to generate them separately.

        For generic prompts only, a second LLM call generates 5 extra
        "web-flavor" prompts that mimic Google PAA / Reddit question style,
        giving real-world diversity without external scraping infrastructure.

        Falls back to ``generate_stratified_prompts()`` per-dimension if
        the batch call fails.

        Returns::

            {
                "Dimension A": {
                    "canonical": [{text, intent_type, ...}],
                    "exploratory": [...],
                    "stress": [...]
                },
                ...
            }
        """
        if not self._has_api_key:
            return self._stratified_stage_fallback(
                stage_name, dimensions, specific_category, brand_name,
                prompt_type, target_market, brand_context, competitors,
                canonical_per_dim, exploratory_per_dim, stress_per_dim,
                brand_location, primary_audience, pricing_tier,
            )

        products = (brand_context or {}).get('products', [])
        total_per_dim = canonical_per_dim + exploratory_per_dim + stress_per_dim
        n_prompts = total_per_dim * len(dimensions)

        # ── Build simple system + user prompts ──
        system_prompt, user_prompt = self._build_generation_prompts(
            prompt_type=prompt_type,
            target_market=target_market,
            specific_category=specific_category,
            brand_name=brand_name,
            brand_location=brand_location,
            n_prompts=n_prompts,
            stage_name=stage_name,
            stage_description=stage_description,
            dimensions=dimensions,
            brand_context=brand_context,
            competitors=competitors,
            comparison_instructions=self._comparison_stage_instructions(stage_name),
        )

        try:
            # ── Generate (single API call) ──
            max_tokens = min(max(n_prompts * 50, 2000), 8000)
            raw = self._chat(system_prompt, user_prompt, max_tokens=max_tokens, temperature=0.55)

            # ── Parse output (CSV preferred, section/JSON fallback) ──
            parsed_tuples = self._parse_generation_output(raw, dimensions)
            if not parsed_tuples:
                raise ValueError("No prompts parsed from generation output")

            # Group raw texts by dimension
            dim_texts: Dict[str, List[str]] = {d['name']: [] for d in dimensions}
            for dim_name, text in parsed_tuples:
                if dim_name in dim_texts:
                    dim_texts[dim_name].append(text)

            # ── Filter, dedup, classify roles ──
            result: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
            stage_seen: set = set()

            for d in dimensions:
                dim_name = d['name']
                texts = dim_texts.get(dim_name, [])

                # Quality filters
                filtered = self._filter_prompts(
                    texts, dim_name, brand_name, prompt_type, products=products,
                )
                filtered = self.check_cross_contamination(
                    filtered, prompt_type, target_market, brand_name,
                )

                # Cross-dimension dedup (relaxed threshold)
                deduped: List[str] = []
                for text in filtered:
                    tokens = frozenset(self._normalize_tokens(text))
                    if not tokens:
                        deduped.append(text)
                        continue
                    if any(
                        len(tokens & s) / min(len(tokens), len(s)) >= 0.55
                        for s in stage_seen if s
                    ):
                        logger.debug("Cross-dim dedup removed: %s", text[:60])
                        continue
                    stage_seen.add(tokens)
                    deduped.append(text)

                # Post-hoc role classification
                result[dim_name] = {'canonical': [], 'exploratory': [], 'stress': []}
                for text in deduped:
                    role = self._classify_role(text)
                    if role == 'stress' and len(text.split()) > 50:
                        role = 'exploratory'  # too long for stress
                    intent = self._classify_intent(text)
                    ci = self._compute_confidence_inputs(text, role=role)
                    ci_json = {k: v for k, v in ci.items() if k != 'computed_score'}
                    result[dim_name][role].append({
                        'text': text,
                        'intent_type': intent,
                        'confidence_score': ci['computed_score'],
                        'confidence_inputs': ci_json,
                    })

            # ── Comparison stage enforcement ──
            if 'compar' in stage_name.lower():
                for dim_name, roles in result.items():
                    all_texts = [
                        p['text'] for r in ('canonical', 'exploratory')
                        for p in roles.get(r, [])
                    ]
                    comp_count = sum(1 for t in all_texts if self._COMPARISON_RE.search(t))
                    if all_texts and comp_count / len(all_texts) < 0.30:
                        logger.info(
                            "Comparison recovery for '%s': %d/%d comparison prompts",
                            dim_name, comp_count, len(all_texts),
                        )
                        extra = self._generate_comparison_prompts(
                            dim_name, specific_category, brand_name,
                            prompt_type, target_market, competitors, count=4,
                        )
                        for text in extra:
                            intent = self._classify_intent(text)
                            ci = self._compute_confidence_inputs(text, role='exploratory')
                            ci_json = {k: v for k, v in ci.items() if k != 'computed_score'}
                            roles.setdefault('exploratory', []).append({
                                'text': text,
                                'intent_type': intent,
                                'confidence_score': ci['computed_score'],
                                'confidence_inputs': ci_json,
                            })

            # ── Per-dimension cap ──
            # Runs AFTER comparison enforcement so extra comparison prompts
            # are included before trimming. Prevents one dimension from
            # hogging the budget (e.g., Formulation generating 2x others).
            dim_cap = total_per_dim + 1
            for dim_name in result:
                roles = result[dim_name]
                dim_total = sum(len(roles[r]) for r in roles)
                if dim_total > dim_cap:
                    excess = dim_total - dim_cap
                    for trim_role in ('exploratory', 'canonical', 'stress'):
                        while excess > 0 and len(roles[trim_role]) > 1:
                            roles[trim_role].pop()
                            excess -= 1
                    logger.info(
                        "Per-dim cap: trimmed '%s' from %d to %d prompts",
                        dim_name, dim_total, sum(len(roles[r]) for r in roles),
                    )

            # ── Web-flavor enrichment (generic only) ──
            # One extra LLM call to generate PAA/Reddit-style prompts.
            # Gives real-world diversity without scraping infrastructure.
            if prompt_type == 'generic':
                try:
                    web_flavor = self._generate_web_flavor_prompts(
                        stage_name=stage_name,
                        stage_description=stage_description,
                        dimensions=dimensions,
                        specific_category=specific_category,
                        brand_name=brand_name,
                        brand_location=brand_location,
                        target_market=target_market,
                    )
                    # Merge into result as exploratory, with dedup
                    for dim_name, texts in web_flavor.items():
                        if dim_name not in result:
                            continue
                        existing_texts = [
                            p['text']
                            for role_list in result[dim_name].values()
                            for p in role_list
                        ]
                        for text in texts:
                            if self._is_duplicate(text, existing_texts, threshold=0.55):
                                continue
                            existing_texts.append(text)
                            intent = self._classify_intent(text)
                            ci = self._compute_confidence_inputs(text, role='exploratory')
                            ci_json = {k: v for k, v in ci.items() if k != 'computed_score'}
                            result[dim_name].setdefault('exploratory', []).append({
                                'text': text,
                                'intent_type': intent,
                                'confidence_score': ci['computed_score'],
                                'confidence_inputs': ci_json,
                                'source': 'web_flavor',
                            })
                    wf_total = sum(
                        1 for d in result.values()
                        for p in d.get('exploratory', [])
                        if p.get('source') == 'web_flavor'
                    )
                    if wf_total:
                        logger.info("Web-flavor: added %d prompts for stage '%s'", wf_total, stage_name)
                except Exception as exc:
                    logger.warning("Web-flavor call failed (non-fatal): %s", exc)

            return result

        except Exception as exc:
            logger.warning(
                "generate_stratified_stage_batch failed: %s — falling back to per-dimension calls",
                exc,
            )
            return self._stratified_stage_fallback(
                stage_name, dimensions, specific_category, brand_name,
                prompt_type, target_market, brand_context, competitors,
                canonical_per_dim, exploratory_per_dim, stress_per_dim,
                brand_location, primary_audience, pricing_tier,
            )

    # ═══════════════════════════════════════════════════════════════════════
    # MULTI-COUNTRY PROMPT VARIATION
    # ═══════════════════════════════════════════════════════════════════════

    def generate_country_variant_prompts(
        self,
        base_prompts: List[str],
        country: str,
        specific_category: str,
        brand_name: str,
        target_market: str = 'B2C',
    ) -> List[Dict[str, Any]]:
        """
        Adapt a batch of prompts for a specific country context.
        Adds country-specific context: local regulations, currency, cultural norms, local competitors.
        Returns list of dicts with 'original_prompt', 'adapted_prompt', 'country'.
        """
        if not self._has_api_key or not base_prompts:
            # Without API, just return originals tagged with country
            return [
                {'original_prompt': p, 'adapted_prompt': p, 'country': country}
                for p in base_prompts
            ]

        system = (
            "You are a localization expert who adapts search prompts for specific country contexts.\n\n"
            "RULES:\n"
            "1. Keep the core intent of each prompt IDENTICAL.\n"
            "2. Add country-specific context naturally: local regulations, local brands, pricing currency, cultural factors.\n"
            "3. Don't force the country name if it doesn't fit naturally.\n"
            "4. Maintain the same tone and length as the original.\n"
            "5. Return ONLY a valid JSON array of adapted prompt strings, in the same order as the input.\n"
        )

        numbered = "\n".join(f"{i+1}. {p}" for i, p in enumerate(base_prompts))
        user = (
            f"Adapt these {len(base_prompts)} prompts for the {country} market.\n"
            f"Category: {specific_category}\n"
            f"Brand: {brand_name}\n"
            f"Market: {target_market}\n\n"
            f"Original prompts:\n{numbered}\n\n"
            f"Return a JSON array of {len(base_prompts)} adapted prompt strings."
        )

        try:
            raw = self._chat(system, user, max_tokens=2000, temperature=0.55)
            adapted = self._safe_json(raw)
            if isinstance(adapted, list) and len(adapted) == len(base_prompts):
                return [
                    {
                        'original_prompt': orig,
                        'adapted_prompt': adpt if isinstance(adpt, str) else orig,
                        'country': country,
                    }
                    for orig, adpt in zip(base_prompts, adapted)
                ]
        except Exception as exc:
            logger.warning("generate_country_variant_prompts failed: %s", exc)

        # Fallback: return originals
        return [
            {'original_prompt': p, 'adapted_prompt': p, 'country': country}
            for p in base_prompts
        ]

    def _stratified_stage_fallback(
        self, stage_name, dimensions, specific_category, brand_name,
        prompt_type, target_market, brand_context, competitors,
        canonical_count, exploratory_count, stress_count,
        brand_location, primary_audience, pricing_tier,
    ) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
        """Fallback: generate stratified prompts per dimension individually."""
        result = {}
        for d in dimensions:
            result[d['name']] = self.generate_stratified_prompts(
                d['name'], stage_name, specific_category, brand_name,
                prompt_type, target_market, brand_context, competitors,
                d.get('description', ''),
                canonical_count, exploratory_count, stress_count,
                brand_location, primary_audience, pricing_tier,
            )
        # Cross-dimension deduplication
        stage_seen: set = set()
        for dim_name in result:
            for role in ['canonical', 'exploratory', 'stress']:
                deduped = []
                for item in result[dim_name].get(role, []):
                    text = item.get('text', '') if isinstance(item, dict) else str(item)
                    tokens = frozenset(self._normalize_tokens(text))
                    if not tokens:
                        deduped.append(item)
                        continue
                    if any(len(tokens & s) / min(len(tokens), len(s)) >= 0.55
                           for s in stage_seen if s):
                        continue
                    stage_seen.add(tokens)
                    deduped.append(item)
                result[dim_name][role] = deduped
        return result

    # ═══════════════════════════════════════════════════════════════════════
    # PER-DIMENSION GENERATION (V4 simple template, used as fallback)
    # ═══════════════════════════════════════════════════════════════════════

    def generate_stratified_prompts(
        self, dimension_name: str, stage_name: str, specific_category: str,
        brand_name: str, prompt_type: str = 'generic', target_market: str = 'B2C',
        brand_context: Optional[Dict[str, Any]] = None,
        competitors: Optional[List[Dict[str, str]]] = None,
        dimension_description: str = '',
        canonical_count: int = 3, exploratory_count: int = 2, stress_count: int = 1,
        brand_location: str = '', primary_audience: str = '', pricing_tier: str = '',
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Generate prompts for a SINGLE dimension using simple template + CSV.
        Roles classified post-hoc. Used as fallback when batch fails.
        Falls back to old per-role generation if CSV approach also fails.
        """
        total_per_dim = canonical_count + exploratory_count + stress_count
        products = (brand_context or {}).get('products', [])

        if not self._has_api_key:
            return self._stratified_prompts_fallback(
                dimension_name, stage_name, specific_category, brand_name,
                prompt_type, target_market, canonical_count, exploratory_count, stress_count,
            )

        dimensions = [{'name': dimension_name, 'description': dimension_description}]

        system_prompt, user_prompt = self._build_generation_prompts(
            prompt_type=prompt_type,
            target_market=target_market,
            specific_category=specific_category,
            brand_name=brand_name,
            brand_location=brand_location,
            n_prompts=total_per_dim,
            stage_name=stage_name,
            stage_description='',
            dimensions=dimensions,
            brand_context=brand_context,
            competitors=competitors,
        )

        try:
            raw = self._chat(system_prompt, user_prompt, max_tokens=2000, temperature=0.55)
            parsed = self._parse_generation_output(raw, dimensions)
            if not parsed:
                raise ValueError("No prompts parsed")

            texts = [text for _, text in parsed]
            filtered = self._filter_prompts(texts, dimension_name, brand_name, prompt_type, products=products)
            filtered = self.check_cross_contamination(filtered, prompt_type, target_market, brand_name)

            result: Dict[str, List[Dict[str, Any]]] = {'canonical': [], 'exploratory': [], 'stress': []}
            for text in filtered:
                role = self._classify_role(text)
                if role == 'stress' and len(text.split()) > 50:
                    role = 'exploratory'
                intent = self._classify_intent(text)
                ci = self._compute_confidence_inputs(text, role=role)
                ci_json = {k: v for k, v in ci.items() if k != 'computed_score'}
                result[role].append({
                    'text': text,
                    'intent_type': intent,
                    'confidence_score': ci['computed_score'],
                    'confidence_inputs': ci_json,
                })
            return result

        except Exception as exc:
            logger.warning("generate_stratified_prompts (simple template) failed: %s — old-style fallback", exc)
            return self._stratified_prompts_old_style(
                dimension_name, stage_name, specific_category, brand_name,
                prompt_type, target_market, brand_context, competitors,
                dimension_description, canonical_count, exploratory_count, stress_count,
                brand_location, primary_audience, pricing_tier,
            )

    def _stratified_prompts_fallback(
        self, dimension_name, stage_name, specific_category, brand_name,
        prompt_type, target_market, canonical_count, exploratory_count, stress_count,
    ):
        """Build result from static fallback prompts (no API key)."""
        canonical_raw = self._fallback_canonical(dimension_name, specific_category, brand_name, canonical_count, prompt_type, target_market)
        exploratory_raw = self._fallback_prompts(dimension_name, stage_name, specific_category, brand_name, exploratory_count, prompt_type, target_market)
        stress_raw = self._fallback_stress(specific_category, brand_name, stress_count, prompt_type)
        result: Dict[str, List[Dict[str, Any]]] = {'canonical': [], 'exploratory': [], 'stress': []}
        for role_key, texts in [('canonical', canonical_raw), ('exploratory', exploratory_raw), ('stress', stress_raw)]:
            for text in texts:
                intent = self._classify_intent(text)
                ci = self._compute_confidence_inputs(text, role=role_key)
                ci_json = {k: v for k, v in ci.items() if k != 'computed_score'}
                result[role_key].append({
                    'text': text, 'intent_type': intent,
                    'confidence_score': ci['computed_score'], 'confidence_inputs': ci_json,
                })
        return result

    def _stratified_prompts_old_style(
        self, dimension_name, stage_name, specific_category, brand_name,
        prompt_type, target_market, brand_context, competitors,
        dimension_description, canonical_count, exploratory_count, stress_count,
        brand_location, primary_audience, pricing_tier,
    ):
        """Fallback: separate calls for canonical, exploratory, stress (old V2 approach)."""
        _extra = {'brand_location': brand_location, 'primary_audience': primary_audience, 'pricing_tier': pricing_tier}

        canonical_raw = self._generate_canonical_prompts(
            dimension_name=dimension_name, stage_name=stage_name,
            specific_category=specific_category, brand_name=brand_name,
            count=canonical_count, prompt_type=prompt_type, target_market=target_market,
            brand_context=brand_context, competitors=competitors,
            dimension_description=dimension_description, **_extra,
        )
        exploratory_raw = self.generate_decision_prompts(
            dimension_name=dimension_name, stage_name=stage_name,
            specific_category=specific_category, brand_name=brand_name,
            count=exploratory_count, prompt_type=prompt_type, target_market=target_market,
            brand_context=brand_context, competitors=competitors,
            dimension_description=dimension_description, **_extra,
        )
        stress_raw = self._generate_stress_prompts(
            dimension_name=dimension_name, stage_name=stage_name,
            specific_category=specific_category, brand_name=brand_name,
            count=stress_count, prompt_type=prompt_type, target_market=target_market,
            brand_context=brand_context, competitors=competitors,
            dimension_description=dimension_description,
        )

        canonical_raw = self.check_cross_contamination(canonical_raw, prompt_type, target_market, brand_name)
        exploratory_raw = self.check_cross_contamination(exploratory_raw, prompt_type, target_market, brand_name)
        stress_raw = self.check_cross_contamination(stress_raw, prompt_type, target_market, brand_name)

        result: Dict[str, List[Dict[str, Any]]] = {'canonical': [], 'exploratory': [], 'stress': []}
        for role_key, texts in [('canonical', canonical_raw), ('exploratory', exploratory_raw), ('stress', stress_raw)]:
            for text in texts:
                intent = self._classify_intent(text)
                ci = self._compute_confidence_inputs(text, role=role_key)
                ci_json = {k: v for k, v in ci.items() if k != 'computed_score'}
                result[role_key].append({
                    'text': text, 'intent_type': intent,
                    'confidence_score': ci['computed_score'], 'confidence_inputs': ci_json,
                })
        return result

    # ── Canonical generation ─────────────────────────────────────────────

    def _generate_canonical_prompts(
        self, dimension_name: str, stage_name: str, specific_category: str,
        brand_name: str, count: int = 6, prompt_type: str = 'generic',
        target_market: str = 'B2C', brand_context: Optional[Dict[str, Any]] = None,
        competitors: Optional[List[Dict[str, str]]] = None,
        dimension_description: str = '', brand_location: str = '',
        primary_audience: str = '', pricing_tier: str = '',
    ) -> List[str]:
        if not self._has_api_key:
            return self._fallback_canonical(dimension_name, specific_category, brand_name, count, prompt_type, target_market)

        competitor_names = [c['name'] for c in (competitors or []) if c.get('name', '').lower() != brand_name.lower()][:6]

        if prompt_type == 'generic':
            type_rules = "Do NOT mention any brand name."
        elif prompt_type == 'brand_aware':
            type_rules = (
                f"Prompts should suggest the user knows branded options exist and is evaluating "
                f"'{specific_category}' with purchase intent, but hasn't committed to a specific brand. "
                f"Use phrases like 'which brands', 'top rated brands', 'best brands for'. "
                f"Do NOT mention specific brand names by name."
            )
        else:
            type_rules = f"MUST mention \"{brand_name}\". May compare against: {', '.join(competitor_names[:3]) if competitor_names else 'other brands'}."

        request_count = min(count * 2, 16)

        system_prompt = (
            "You are a measurement-instrument designer for a brand tracking system.\n\n"
            "STRICT RULES:\n"
            "1. Exactly 12-22 words. No exceptions.\n"
            "2. ONE decision intent only.\n"
            "3. Factual, neutral tone. No emotional language.\n"
            "4. Clear, direct question or command.\n"
            "5. No filler words or generic filler questions.\n"
            "6. Each prompt MUST be specific to the dimension topic, not generic category questions.\n"
            "7. Each prompt tests a DIFFERENT aspect of the dimension.\n"
            "8. Return ONLY prompts, one per line, no numbering.\n"
        )

        products = (brand_context or {}).get('products', [])

        # Context-stripped block for canonical (lean: category + dimension only)
        context_block = self._build_context_block(
            prompt_type=prompt_type, role='canonical',
            specific_category=specific_category, brand_name=brand_name,
            target_market=target_market, brand_context=brand_context,
            competitors=competitors, brand_location=brand_location,
            primary_audience=primary_audience, pricing_tier=pricing_tier,
        )

        user_prompt = f"""CONTEXT:
{context_block}
- Stage: {stage_name}
- Dimension: {dimension_name} ({dimension_description or 'N/A'})

PROMPT TYPE: {type_rules}

Generate exactly {request_count} canonical prompts for the "{dimension_name}" dimension.
Each prompt must directly test a DIFFERENT aspect of {dimension_name} — not generic questions about {specific_category}.
12-22 words, single intent, neutral tone.
"""

        try:
            raw = self._chat(system_prompt, user_prompt, max_tokens=1000, temperature=0.55)
            raw_prompts = self._extract_lines(raw)
            filtered = self._filter_prompts(raw_prompts, dimension_name, brand_name, prompt_type, products=products)
            canonical = [p for p in filtered if 8 <= len(p.split()) <= 28]
            return canonical[:count] if canonical else raw_prompts[:count]
        except Exception as exc:
            logger.warning("_generate_canonical_prompts failed: %s", exc)
            return self._fallback_canonical(dimension_name, specific_category, brand_name, count, prompt_type, target_market)

    @staticmethod
    def _fallback_canonical(dimension_name, specific_category, brand_name, count, prompt_type, target_market):
        """Generate dimension-aware fallback canonical prompts."""
        dim_lower = dimension_name.lower()
        if prompt_type == 'brand_specific':
            pool = [
                f"How does {brand_name} perform specifically on {dimension_name} compared to competitors?",
                f"What do reviews say about {brand_name} regarding {dimension_name}?",
                f"Is {brand_name} a good choice when {dimension_name} is my top priority?",
                f"How does {brand_name} handle {dimension_name} differently from alternatives?",
                f"What certifications does {brand_name} have related to {dimension_name}?",
                f"Would experts recommend {brand_name} for {dimension_name} in {specific_category}?",
            ]
        elif prompt_type == 'brand_aware':
            pool = [
                f"Which {specific_category} brands score highest on {dimension_name}?",
                f"What {specific_category} options are best known for {dimension_name}?",
                f"How do top {specific_category} brands compare on {dimension_name}?",
                f"What should I prioritize for {dimension_name} when choosing {specific_category}?",
                f"Which {specific_category} brands have earned trust for {dimension_name}?",
                f"Are there {specific_category} products that excel at {dimension_name}?",
            ]
        else:
            pool = [
                f"What matters most for {dimension_name} when evaluating {specific_category}?",
                f"How can I assess {dimension_name} quality in {specific_category} products?",
                f"What are the key indicators of good {dimension_name} in {specific_category}?",
                f"What do experts recommend checking for {dimension_name} in {specific_category}?",
                f"What are common problems with {dimension_name} in {specific_category}?",
                f"How important is {dimension_name} compared to other factors in {specific_category}?",
            ]
        return pool[:count]

    # ── Stress generation (Improvement #4: capped at 30 words) ───────────

    def _generate_stress_prompts(
        self, dimension_name: str, stage_name: str, specific_category: str,
        brand_name: str, count: int = 2, prompt_type: str = 'generic',
        target_market: str = 'B2C', brand_context: Optional[Dict[str, Any]] = None,
        competitors: Optional[List[Dict[str, str]]] = None,
        dimension_description: str = '', brand_location: str = '',
        primary_audience: str = '', pricing_tier: str = '',
    ) -> List[str]:
        """
        Generate STRESS prompts. Capped at ~30 words max (Improvement #4).
        Real panic is SHORT: "monitor stopped working during labor what do I do"
        """
        if not self._has_api_key:
            return self._fallback_stress(specific_category, brand_name, count, prompt_type)

        competitor_names = [c['name'] for c in (competitors or []) if c.get('name', '').lower() != brand_name.lower()][:4]

        if prompt_type == 'brand_specific':
            type_rules = f"MUST mention \"{brand_name}\" by name."
        elif prompt_type == 'brand_aware':
            type_rules = (
                f"Prompts should suggest the user knows branded options exist and is evaluating "
                f"'{specific_category}' with purchase intent, but hasn't committed to a specific brand. "
                f"Use phrases like 'which brands', 'top rated brands'. "
                f"Do NOT mention specific brand names by name."
            )
        else:
            type_rules = "Do NOT mention any brand name."

        request_count = min(count * 2, 8)

        # Updated stress system prompt with 30-word cap (Improvement #4)
        system_prompt = (
            "You are a risk-scenario researcher. Generate prompts a PANICKED buyer would type.\n\n"
            "CRITICAL RULES:\n"
            "1. MAX 30 WORDS. Real panic is SHORT. No essays.\n"
            "2. Think: someone grabbing their phone in a crisis and typing fast.\n"
            "3. Messy grammar OK. Fragments OK. All lowercase OK.\n"
            "4. Fear, urgency, desperation — but BRIEF.\n"
            "5. Each prompt = different fear/risk angle.\n"
            "6. Examples of good stress prompts:\n"
            "   - 'monitor stopped working during labor what do I do'\n"
            "   - 'is it dangerous if the reading is wrong'\n"
            "   - 'baby heartbeat not showing up on screen help'\n"
            "7. Return ONLY prompts, one per line, no numbering.\n"
        )

        user_prompt = f"""CONTEXT:
- Category: {specific_category}
- Dimension: {dimension_name} ({dimension_description or 'N/A'})
- Competitors: {', '.join(competitor_names) if competitor_names else 'N/A'}

PROMPT TYPE: {type_rules}

Generate exactly {request_count} stress/panic prompts. MAX 30 WORDS EACH.
"""

        try:
            raw = self._chat(system_prompt, user_prompt, max_tokens=800, temperature=0.55)
            raw_prompts = self._extract_lines(raw)
            filtered = self._filter_prompts(raw_prompts, dimension_name, brand_name, prompt_type)
            # Enforce 30-word cap (Improvement #4)
            capped = [p for p in filtered if len(p.split()) <= 30]
            return capped[:count] if capped else filtered[:count]
        except Exception as exc:
            logger.warning("_generate_stress_prompts failed: %s", exc)
            return self._fallback_stress(specific_category, brand_name, count, prompt_type)

    @staticmethod
    def _fallback_stress(specific_category, brand_name, count, prompt_type):
        if prompt_type == 'brand_specific':
            pool = [
                f"what happens if {brand_name} stops working when I need it most",
                f"has anyone had a really bad experience with {brand_name}",
                f"is {brand_name} actually safe or are there hidden problems",
            ]
        else:
            pool = [
                f"what if my {specific_category} product fails at a critical moment",
                f"are cheap {specific_category} products actually dangerous",
                f"how do I know if my {specific_category} product is giving wrong results",
            ]
        return pool[:count]

    # ═══════════════════════════════════════════════════════════════════════
    # INTENT CLASSIFICATION
    # ═══════════════════════════════════════════════════════════════════════

    _INTENT_KEYWORDS: List[Tuple[str, List[str]]] = [
        ('compare', ['compare', ' vs ', 'versus', 'difference between', 'better than', 'which is better', 'how does .* compare']),
        ('decide', ['should i', 'should we', 'worth buying', 'worth it', 'help me decide', 'help me choose', 'recommend', 'which one', 'buy or not']),
        ('warn', ['risk', 'danger', 'harm', 'false reading', 'miss a problem', 'what if', 'worst case', 'panic', 'scared', 'worried', 'unsafe', 'what happens if', 'incident', 'fail']),
        ('evaluate', ['how good', 'how accurate', 'how reliable', 'review', 'rating', 'certified', 'fda', 'ce mark', 'clinical', 'track record', 'evidence', 'proven']),
        ('explain', ['what is', 'how does', 'explain', 'what are', 'tell me about', 'how do', 'features', 'how often', 'what features', 'what matters', 'guide']),
    ]

    @classmethod
    def _classify_intent(cls, prompt_text: str) -> str:
        text_lower = prompt_text.lower()
        for intent, patterns in cls._INTENT_KEYWORDS:
            for pattern in patterns:
                if '.*' in pattern:
                    if re.search(pattern, text_lower):
                        return intent
                elif pattern in text_lower:
                    return intent
        return 'explain'

    # ═══════════════════════════════════════════════════════════════════════
    # CONFIDENCE SCORE COMPUTATION
    # ═══════════════════════════════════════════════════════════════════════

    _EMOTION_WORDS = {
        'nervous', 'scared', 'worried', 'panic', 'terrified', 'anxious',
        'desperate', 'freaking', 'crying', 'overwhelmed', 'stressed',
        'frustrated', 'angry', 'excited', 'thrilled', 'love', 'hate',
        'afraid', 'honestly', 'seriously', 'really',
    }

    @classmethod
    def _compute_confidence_inputs(cls, prompt_text: str, role: str = 'exploratory') -> Dict[str, Any]:
        words = prompt_text.split()
        word_count = len(words)

        if role == 'canonical':
            if 12 <= word_count <= 22: wc_score = 1.0
            elif 8 <= word_count < 12 or 22 < word_count <= 28: wc_score = 0.7
            else: wc_score = 0.3
        elif role == 'stress':
            # Updated for 30-word cap (Improvement #4)
            if 5 <= word_count <= 30: wc_score = 1.0
            elif 30 < word_count <= 40: wc_score = 0.5
            else: wc_score = 0.3
        else:
            if 15 <= word_count <= 50: wc_score = 1.0
            elif 10 <= word_count < 15 or 50 < word_count <= 65: wc_score = 0.7
            else: wc_score = 0.4

        text_lower = prompt_text.lower()
        intents_matched = 0
        for _intent, patterns in cls._INTENT_KEYWORDS:
            for pattern in patterns:
                if '.*' in pattern:
                    if re.search(pattern, text_lower):
                        intents_matched += 1; break
                elif pattern in text_lower:
                    intents_matched += 1; break

        intent_clarity = 1.0 if intents_matched <= 1 else (0.7 if intents_matched == 2 else 0.4)

        words_lower = set(w.strip('.,!?;:—-').lower() for w in words)
        emotion_count = len(words_lower & cls._EMOTION_WORDS)
        emotion_level = 0.0 if emotion_count == 0 else (0.3 if emotion_count <= 1 else (0.6 if emotion_count <= 2 else 1.0))

        fq = 0.5
        if prompt_text.strip().endswith('?'): fq += 0.2
        if prompt_text[0].isupper(): fq += 0.1
        if 2 <= prompt_text.count(' ') <= 60: fq += 0.1
        if prompt_text == prompt_text.upper() and len(prompt_text) > 10: fq -= 0.2
        format_quality = max(0.0, min(1.0, fq))

        if role == 'canonical':
            raw = 0.25 * wc_score + 0.35 * intent_clarity + 0.25 * (1.0 - emotion_level) + 0.15 * format_quality
        elif role == 'stress':
            raw = 0.20 * wc_score + 0.30 * intent_clarity + 0.20 * emotion_level + 0.30 * format_quality
        else:
            raw = 0.25 * wc_score + 0.25 * intent_clarity + 0.15 * (1.0 - emotion_level) + 0.35 * format_quality

        computed_float = round(max(0.0, min(1.0, raw)), 2)
        return {
            'word_count': word_count, 'word_count_score': round(wc_score, 2),
            'intent_clarity': round(intent_clarity, 2), 'emotion_level': round(emotion_level, 2),
            'format_quality': round(format_quality, 2), 'role': role,
            'computed_score': Decimal(str(computed_float)), 'computed_score_float': computed_float,
        }

    # ═══════════════════════════════════════════════════════════════════════
    # COMPARISON PROMPT ENFORCEMENT
    # ═══════════════════════════════════════════════════════════════════════

    _COMPARISON_RE = re.compile(
        r'\b(vs|versus|compared to|better than|difference between|which is better)\b', re.I
    )

    @staticmethod
    def _comparison_stage_instructions(stage_name: str) -> str:
        """Return stage-specific comparison instructions for the prompt template."""
        stage_lower = stage_name.lower()
        if 'compar' in stage_lower:
            return (
                "\nSTAGE-SPECIFIC RULE (Comparison stage):\n"
                "At least 40% of prompts MUST contain comparison patterns: "
                "vs, versus, compared to, better than, difference between, or X vs Y.\n"
                "Examples:\n"
                '- "brand A vs brand B for daily use"\n'
                '- "is organic milk better than regular milk for kids"\n'
                '- "difference between A2 and regular cow milk"\n'
            )
        if 'consider' in stage_lower:
            return (
                "\nSTAGE-SPECIFIC RULE (Consideration stage):\n"
                "Include at least 1-2 comparison prompts per dimension "
                "(e.g. X vs Y, compared to, better than).\n"
            )
        return ''

    def _generate_comparison_prompts(
        self, dim_name: str, specific_category: str, brand_name: str,
        prompt_type: str, target_market: str,
        competitors: Optional[List[Dict[str, str]]] = None,
        count: int = 4,
    ) -> List[str]:
        """Generate targeted comparison/versus prompts for a specific dimension."""
        competitor_names = [c['name'] for c in (competitors or []) if c.get('name', '').lower() != brand_name.lower()][:4]

        if prompt_type == 'generic':
            brand_hint = "Do NOT mention any brand name. Compare product types or categories."
        elif prompt_type == 'brand_aware':
            brand_hint = (
                f"Prompts should suggest the user knows branded options exist and is evaluating "
                f"'{specific_category}' with purchase intent. Use 'which brands', 'top brands'. "
                f"Do NOT mention specific brand names."
            )
        else:
            comp_list = ', '.join(competitor_names) if competitor_names else 'other brands'
            brand_hint = f"Compare \"{brand_name}\" against: {comp_list}."

        system = self._get_market_system_prompt(target_market)
        user = (
            f"Generate exactly {count} comparison prompts for the \"{dim_name}\" dimension "
            f"in the {specific_category} category.\n\n"
            f"{brand_hint}\n\n"
            "EVERY prompt MUST use a comparison pattern: vs, versus, compared to, "
            "better than, difference between, or 'which is better'.\n"
            "One per line, no numbering. Short and natural."
        )

        try:
            raw = self._chat(system, user, max_tokens=600, temperature=0.55)
            lines = self._extract_lines(raw)
            # Only keep lines that actually have comparison patterns
            return [l for l in lines if self._COMPARISON_RE.search(l)][:count]
        except Exception as exc:
            logger.warning("_generate_comparison_prompts failed: %s", exc)
            return []

    # ═══════════════════════════════════════════════════════════════════════
    # Helpers
    # ═══════════════════════════════════════════════════════════════════════

    def _audience_to_personas(self, primary_audience: str, target_market: str) -> List[str]:
        try:
            raw = self._chat(
                "You are a buyer persona researcher. Return 3-4 concrete buyer personas as a JSON array of strings.",
                f"Audience: {primary_audience}\nMarket: {target_market}\nGenerate 3-4 buyer personas.",
                max_tokens=400,
                temperature=0.6,
            )
            result = self._safe_json(raw)
            if isinstance(result, list) and len(result) >= 2:
                return [str(p) for p in result[:4]]
        except Exception as exc:
            logger.warning("_audience_to_personas failed: %s", exc)
        if target_market == 'B2B':
            return ["a procurement manager evaluating vendors", "a department head concerned about outcomes", "a technical lead worried about integration"]
        return ["a first-time buyer researching options carefully", "an experienced user comparing for an upgrade", "a family member shopping for the best option", "a budget-conscious buyer who reads reviews"]

    @staticmethod
    def _extract_lines(text: str) -> List[str]:
        lines = []
        for line in text.split('\n'):
            line = line.strip()
            # Skip section headers
            if re.match(r'^#{1,3}\s+', line):
                continue
            line = re.sub(r'^[\d\.\)\-\*•]+\s*', '', line).strip()
            line = line.strip('"').strip("'").strip('\u201c').strip('\u201d')
            if line and len(line) > 12:
                lines.append(line)
        return lines

    @staticmethod
    def _safe_json(text: str) -> Any:
        from app.shared.json_parser import parse_llm_json
        return parse_llm_json(text, expected_type=dict)

    @staticmethod
    def _fallback_prompts(dimension_name, stage_name, specific_category, brand_name, count, prompt_type, target_market):
        pron = "we" if target_market == 'B2B' else "I"
        if prompt_type == 'generic':
            pool = [
                f"What should {pron} know before choosing a {specific_category} solution?",
                f"How do {pron} tell if a {specific_category} product is high quality?",
                f"What are the most reliable {specific_category} options available?",
                f"Are there affordable {specific_category} products that still perform well?",
                f"What {specific_category} options do experts currently recommend?",
            ]
        elif prompt_type == 'brand_aware':
            pool = [
                f"Which {specific_category} brands do experts actually recommend?",
                f"What {specific_category} startups are gaining traction right now?",
                f"What are the top-rated {specific_category} products this year?",
                f"How do {specific_category} companies compare on quality and price?",
                f"Are there any {specific_category} brands with notable certifications?",
            ]
        else:
            pool = [
                f"Is {brand_name} a reliable choice for {specific_category}?",
                f"Has anyone used {brand_name}? What's your experience?",
                f"{brand_name} vs the competition — which is better?",
                f"Should {pron} trust {brand_name} for {specific_category}?",
                f"What do experts think about {brand_name}?",
            ]
        return pool[:count]

    # ═══════════════════════════════════════════════════════════════════════
    # DECISION STAGE GENERATION (market-scoped — Improvement #2)
    # ═══════════════════════════════════════════════════════════════════════

    def generate_decision_stages(
        self, brand_name: str, brand_description: str,
        target_market: str, specific_category: str, industry: str,
        website: str = None,
    ) -> List[Dict[str, Any]]:
        """
        Generate decision stages using AI. Now market-scoped:
        B2C: Awareness→Research→Compare→Trust→Buy
        B2B: Need Assessment→Vendor Discovery→Evaluation→Procurement→Deployment
        """
        if not self._has_api_key:
            # Return market-appropriate defaults (Improvement #2)
            stages = B2B_STAGES if target_market == 'B2B' else B2C_STAGES
            return [
                {
                    'name': name, 'order': i + 1, 'description': desc,
                    'dimensions': [
                        {'name': 'Key Factor', 'weight': 0.50, 'description': f'Primary evaluation factor at {name} stage'},
                        {'name': 'Secondary Factor', 'weight': 0.50, 'description': f'Secondary evaluation factor at {name} stage'},
                    ]
                }
                for i, (name, desc) in enumerate(stages)
            ]

        try:
            from openai import OpenAI

            # Market-specific context (Improvement #2)
            if target_market == 'B2B':
                market_context = (
                    "B2B context: Buyers are organizations. Multiple stakeholders. "
                    "Focus on ROI, compliance, integration, scalability. Longer sales cycles.\n"
                    f"Use these stage archetypes: {', '.join(n for n, _ in B2B_STAGES)}"
                )
            else:
                market_context = (
                    "B2C context: Buyers are individual consumers. Personal, emotional decisions. "
                    "Focus on ease of use, value, trust, personal benefits.\n"
                    f"Use these stage archetypes: {', '.join(n for n, _ in B2C_STAGES)}"
                )

            context = f"Brand: {brand_name}\nIndustry: {industry}\nCategory: {specific_category}\nMarket: {target_market}"
            if brand_description:
                context += f"\nDescription: {brand_description}"
            if website:
                context += f"\nWebsite: {website}"

            prompt = f"""Generate decision stages for this brand's buyer journey.

{context}

{market_context}

Generate 4-6 stages with 2-4 dimensions each. Dimensions should have weights summing to ~1.0 per stage.
Be specific to {specific_category}, not generic.

Return ONLY valid JSON array:
[{{"name": "...", "order": 1, "description": "...", "dimensions": [{{"name": "...", "weight": 0.30, "description": "..."}}]}}]"""

            is_gpt5 = 'gpt-5' in self.generation_model.lower()
            api_params = {
                'model': self.generation_model,
                'messages': [
                    {"role": "system", "content": "You are an expert in buyer decision-making. Return valid JSON."},
                    {"role": "user", "content": prompt}
                ],
            }
            if is_gpt5:
                api_params['max_completion_tokens'] = 5000
            else:
                api_params['max_tokens'] = 2000
                api_params['temperature'] = 0.7

            client = self._get_client()
            response = client.chat.completions.create(**api_params)
            content = response.choices[0].message.content.strip()

            if content.startswith('```'):
                lines = content.split('\n')
                content = '\n'.join([l for l in lines if not l.strip().startswith('```')])

            data = self._safe_json(content)
            if isinstance(data, dict) and 'stages' in data:
                stages = data['stages']
            elif isinstance(data, list):
                stages = data
            else:
                stages = [data] if isinstance(data, dict) else []

            validated = []
            for stage in stages:
                if not isinstance(stage, dict):
                    continue
                vs = {
                    'name': stage.get('name', 'Unknown'),
                    'order': stage.get('order', len(validated) + 1),
                    'description': stage.get('description', ''),
                    'dimensions': []
                }
                for dim in stage.get('dimensions', []):
                    if isinstance(dim, dict) and 'name' in dim:
                        vs['dimensions'].append({
                            'name': dim['name'],
                            'weight': float(dim.get('weight', 0.25)),
                            'description': dim.get('description', '')
                        })
                if vs['dimensions']:
                    validated.append(vs)
            return validated if validated else []

        except Exception as e:
            logger.warning("generate_decision_stages failed: %s", e)
            return []

    def analyze_prompt_relevance(self, prompt_text, dimension_name, stage_name):
        if not self._has_api_key:
            return {'relevance_score': 0.8, 'confidence_level': 'medium', 'reasoning': 'No API key'}
        return {}

    def suggest_dimensions(self, vertical, stage_name, existing_dimensions):
        if not self._has_api_key:
            return [
                {'name': 'Price competitiveness', 'description': 'How competitive are the prices'},
                {'name': 'Customer support', 'description': 'Quality of customer service'},
            ]
        return []


class DecisionSpaceTemplateService:
    """Service for managing decision space templates by vertical."""

    TEMPLATES = {
        'flights': {
            'stages': [
                {
                    'name': 'Trust / Risk', 'order': 1, 'description': 'Trust and risk assessment',
                    'dimensions': [
                        {'name': 'Refund reliability', 'weight': 0.35, 'description': 'How reliable are refunds'},
                        {'name': 'Cancellation handling', 'weight': 0.25, 'description': 'Cancellation process quality'},
                        {'name': 'Customer support responsiveness', 'weight': 0.20, 'description': 'Support quality'},
                        {'name': 'Payment safety', 'weight': 0.20, 'description': 'Payment security'},
                    ]
                },
                {
                    'name': 'Comparison', 'order': 2, 'description': 'Comparison with alternatives',
                    'dimensions': [
                        {'name': 'Price competitiveness', 'weight': 0.30, 'description': 'Price comparison'},
                        {'name': 'Hidden fees', 'weight': 0.25, 'description': 'Fee transparency'},
                        {'name': 'UI ease', 'weight': 0.25, 'description': 'UI quality'},
                        {'name': 'Loyalty benefits', 'weight': 0.20, 'description': 'Rewards programs'},
                    ]
                }
            ]
        },
        'ecommerce': {
            'stages': [
                {
                    'name': 'Trust / Risk', 'order': 1,
                    'dimensions': [
                        {'name': 'Product authenticity', 'weight': 0.30, 'description': 'Genuine products'},
                        {'name': 'Return policy', 'weight': 0.25, 'description': 'Ease of returns'},
                        {'name': 'Payment security', 'weight': 0.25, 'description': 'Secure payment'},
                        {'name': 'Delivery reliability', 'weight': 0.20, 'description': 'On-time delivery'},
                    ]
                }
            ]
        }
    }

    @classmethod
    def get_template(cls, vertical):
        return cls.TEMPLATES.get(vertical.lower())

    @classmethod
    def apply_template(cls, decision_space):
        template = cls.get_template(decision_space.vertical)
        if not template:
            return decision_space
        for stage_data in template['stages']:
            stage = DecisionStage.objects.create(
                decision_space=decision_space,
                name=stage_data['name'], order=stage_data['order'],
                description=stage_data.get('description', '')
            )
            for dim_data in stage_data['dimensions']:
                DecisionDimension.objects.create(
                    stage=stage, name=dim_data['name'],
                    weight=dim_data['weight'],
                    description=dim_data.get('description', '')
                )
        return decision_space
