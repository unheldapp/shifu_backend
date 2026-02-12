"""
Service layer for Decision Space operations.
Handles export, OpenAI integration, and business logic.

Prompt generation uses a 3-phase pipeline:
  Phase 1 — Research & Context Gathering (web search)
  Phase 2 — Multi-Persona Chain-of-Thought Generation (now BATCHED per stage)
  Phase 3 — Quality Filtering, Naturalness Scoring & Deduplication

V2 Improvements:
  - B2B/B2C market isolation with completely different system prompts
  - Naturalness scoring pass (LLM-based, kills prompts scoring <6/10)
  - Shorter stress prompts (30 word cap)
  - Improved deduplication (normalized tokens + lower threshold)
  - Cross-contamination quality gate
  - Batch generation (all dimensions for a stage in one call)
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
2. Max 25 words. Shorter is better. Real people don't write essays.
3. First person singular: "I", "my", "me". Never "we" or "our facility".
4. Emotional language is OK — worry, excitement, frustration are natural.
5. No jargon, no marketing-speak, no corporate vocabulary.
6. Vary structure: questions, commands ("compare…"), half-sentences ("best X for…").
7. Personas are individual consumers: parents, patients, students, shoppers.
8. Return ONLY prompts, one per line, no numbering or bullets.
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
8. Return ONLY prompts, one per line, no numbering or bullets.
"""

# Cross-contamination detection patterns (Improvement #6)
_B2B_SMELL_PATTERNS = [
    re.compile(r'\b(procurement|vendor|RFP|SLA|compliance|scalab|enterprise|deploy|integration)\b', re.I),
]
_B2C_SMELL_PATTERNS = [
    re.compile(r'\b(my baby|my pregnancy|I feel|I\'m scared|my family|as a mom|as a parent)\b', re.I),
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
    Smart prompt generation service with market-isolated pipelines.

    V2 features:
      - Completely separate B2B vs B2C system prompts & personas
      - Batch generation: one API call per stage (not per dimension)
      - Naturalness scoring: LLM rates each prompt 1-10, kills <6
      - Improved dedup: normalized tokens, lower threshold (0.60)
      - Cross-contamination quality gate
      - Stress prompts capped at 30 words
    """

    _TEMPLATE_PATTERNS = [
        re.compile(r'^what are the best .+ tools for .+\?$', re.I),
        re.compile(r'^how can (i|we) evaluate .+ in .+ solutions\?$', re.I),
        re.compile(r'^how reliable is .+ for .+ in .+\?$', re.I),
    ]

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

    def _chat(self, system: str, user: str, max_tokens: int = 2000) -> str:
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
        else:
            params['max_tokens'] = max_tokens
            params['temperature'] = 0.7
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
            "You are a brand research analyst. Given a brand and its context, "
            "return a detailed JSON object. Use your knowledge and reasoning. "
            "Return ONLY valid JSON, nothing else."
        )
        user = (
            f"Research the brand \"{brand_name}\" in the {specific_category} space.\n"
            f"Website: {website or 'N/A'}\nKnown products: {product_hint}\n"
            f"Description: {description or 'N/A'}\n\n"
            f"Return JSON with keys: brand_summary, products, buyer_concerns, "
            f"review_themes, market_position, key_differentiators"
        )
        try:
            raw = self._web_search(f"{brand_name} {specific_category} reviews products competitors {website}")
            if raw and len(raw) > 100:
                parsed = self._chat(system, f"Based on this research about {brand_name}:\n\n{raw[:3000]}\n\nReturn structured JSON.", max_tokens=1200)
            else:
                parsed = self._chat(system, user, max_tokens=1200)
            data = self._safe_json(parsed)
            if data and isinstance(data, dict) and data.get('brand_summary'):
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

    # ── Competitor Discovery (now market-aware — Improvement #2) ─────────

    def discover_competitors(
        self, brand_name: str, specific_category: str,
        decision_space: Optional['DecisionSpace'] = None,
        target_market: str = 'B2C',
    ) -> List[Dict[str, str]]:
        """
        Discover competitors. Market-aware: B2C finds consumer brands,
        B2B finds enterprise vendors/solutions.
        """
        if not self._has_api_key:
            return self._fallback_competitors(brand_name, specific_category)

        # Market-scoped competitor discovery (Improvement #2)
        if target_market == 'B2B':
            market_hint = (
                "Focus on enterprise vendors, institutional suppliers, and B2B solution providers. "
                "These are companies that sell to hospitals, businesses, or organizations — NOT consumer brands."
            )
        else:
            market_hint = (
                "Focus on consumer-facing brands and products. "
                "These are brands that individual buyers/consumers would compare — NOT enterprise vendors."
            )

        system = (
            "You are a competitive intelligence analyst. "
            "Return ONLY a valid JSON array of competitor objects. "
            "Each object: {\"name\": \"<brand name>\", \"type\": \"primary\" | \"substitute\"}. "
            f"{market_hint}"
        )
        user = (
            f"List the main competitors and substitute alternatives for "
            f"\"{brand_name}\" in the {specific_category} {target_market} market.\n"
            f"Include 5-10 competitors. Use real brand names."
        )

        competitors = []
        try:
            raw = self._web_search(f"{brand_name} {target_market} competitors alternatives {specific_category} market")
            if raw and len(raw) > 50:
                parsed = self._chat(system, f"Based on this research:\n\n{raw[:2000]}\n\nExtract {target_market} competitors for {brand_name}.", max_tokens=600)
            else:
                parsed = self._chat(system, user, max_tokens=600)
            result = self._safe_json(parsed)
            if isinstance(result, list):
                competitors = result
            elif isinstance(result, dict):
                competitors = result.get('competitors', result.get('data', []))
        except Exception as exc:
            logger.warning("discover_competitors failed: %s", exc)

        cleaned = []
        brand_lower = brand_name.lower()
        for comp in competitors:
            if not isinstance(comp, dict):
                continue
            name = comp.get('name', '').strip()
            ctype = comp.get('type', 'primary')
            if ctype not in ('primary', 'substitute', 'generic'):
                ctype = 'primary'
            if name and name.lower() != brand_lower and len(name) > 1:
                cleaned.append({"name": name, "type": ctype})

        if not cleaned:
            cleaned = self._fallback_competitors(brand_name, specific_category)

        if decision_space:
            for comp in cleaned:
                CompetitorContext.objects.get_or_create(
                    decision_space=decision_space, name=comp['name'],
                    defaults={'competitor_type': comp['type']},
                )
        return cleaned

    def discover_competitors_enriched(
        self, brand_name: str, specific_category: str,
        region_context: str = '', seed_competitors: Optional[List[str]] = None,
        brand_products: Optional[List[str]] = None,
        decision_space: Optional['DecisionSpace'] = None,
        target_market: str = 'B2C',
    ) -> List[Dict[str, str]]:
        """Enhanced competitor discovery with region/product awareness. Now market-scoped."""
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
                parsed = self._chat(system, f"Based on this research:\n\n{raw[:3000]}\n\nExtract competitors.{seed_hint}", max_tokens=1200)
            else:
                parsed = self._chat(system, user, max_tokens=1200)
            result = self._safe_json(parsed)
            if isinstance(result, list):
                competitors = result
            elif isinstance(result, dict):
                competitors = result.get('competitors', result.get('data', []))
        except Exception as exc:
            logger.warning("discover_competitors_enriched failed: %s", exc)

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
        """Return market-appropriate personas (Improvement #2)."""
        if primary_audience and self._has_api_key:
            return self._audience_to_personas(primary_audience, target_market)
        if target_market == 'B2B':
            return [
                f"a procurement manager evaluating {specific_category} vendors for the organization",
                f"a clinical director concerned about patient outcomes and regulatory compliance",
                "an IT administrator worried about system integration, data security, and uptime SLAs",
                "a CFO evaluating ROI and total cost of ownership across vendor options",
            ]
        else:
            return [
                f"a first-time buyer nervously researching {specific_category} options",
                f"an experienced user comparing {specific_category} products for an upgrade",
                "a family member shopping for the best option as a gift or for a loved one",
                "a budget-conscious buyer who reads every review before purchasing",
            ]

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
        buyer_concerns = (brand_context or {}).get('buyer_concerns', [])
        products = (brand_context or {}).get('products', [])
        review_themes = (brand_context or {}).get('review_themes', [])
        personas = self._get_market_personas(target_market, specific_category, primary_audience)

        # Type-specific rules
        if prompt_type == 'generic':
            type_rules = "• Do NOT mention any brand name.\n• Prompts sound like someone exploring the category."
        elif prompt_type == 'brand_aware':
            type_rules = f"• Do NOT mention specific brand names, but reference '{specific_category}' explicitly."
        else:
            type_rules = (
                f"• MUST mention \"{brand_name}\" by name in every prompt.\n"
                f"• May compare against: {', '.join(competitor_names) if competitor_names else 'other brands'}."
            )

        request_count = min(count * 2, 20)

        # Market-scoped system prompt (Improvement #2)
        system_prompt = self._get_market_system_prompt(target_market)

        location_line = f"- Brand location: {brand_location}" if brand_location else ""
        pricing_line = f"- Pricing tier: {pricing_tier}" if pricing_tier else ""

        user_prompt = f"""CONTEXT:
- Brand: {brand_name}
- Category: {specific_category}
- Target market: {target_market}
{location_line}
- Decision stage: {stage_name}
- Dimension: {dimension_name} ({dimension_description or 'N/A'})
- Products: {', '.join(products[:5]) if products else 'N/A'}
- Competitors: {', '.join(competitor_names) if competitor_names else 'none'}
- Buyer concerns: {', '.join(buyer_concerns[:5]) if buyer_concerns else 'N/A'}
{pricing_line}

PERSONAS:
{chr(10).join(f'  - {p}' for p in personas)}

PROMPT TYPE RULES:
{type_rules}

Generate exactly {request_count} diverse prompts for the "{dimension_name}" dimension.
Each from a different angle or persona. One per line, no numbering.
"""

        try:
            raw = self._chat(system_prompt, user_prompt, max_tokens=1500)
            raw_prompts = self._extract_lines(raw)
            filtered = self._filter_prompts(raw_prompts, dimension_name, brand_name, prompt_type)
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
        buyer_concerns = (brand_context or {}).get('buyer_concerns', [])
        personas = self._get_market_personas(target_market, specific_category, primary_audience)

        if prompt_type == 'generic':
            type_rules = "Do NOT mention any brand name."
        elif prompt_type == 'brand_aware':
            type_rules = f"Reference '{specific_category}' but NOT specific brand names."
        else:
            type_rules = f"MUST mention \"{brand_name}\" by name. May compare against: {', '.join(competitor_names) if competitor_names else 'other brands'}."

        dim_list = "\n".join(f"  {i+1}. {d['name']}: {d.get('description', 'N/A')}" for i, d in enumerate(dimensions))

        system_prompt = self._get_market_system_prompt(target_market)

        user_prompt = f"""CONTEXT:
- Brand: {brand_name} | Category: {specific_category} | Market: {target_market}
- Stage: {stage_name}
- Products: {', '.join(products[:5]) if products else 'N/A'}
- Competitors: {', '.join(competitor_names) if competitor_names else 'none'}
- Buyer concerns: {', '.join(buyer_concerns[:5]) if buyer_concerns else 'N/A'}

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
            raw = self._chat(system_prompt, user_prompt, max_tokens=3000)
            data = self._safe_json(raw)
            if isinstance(data, dict) and data:
                result = {}
                for d in dimensions:
                    dim_prompts = data.get(d['name'], [])
                    if isinstance(dim_prompts, list):
                        cleaned = [p for p in dim_prompts if isinstance(p, str) and len(p) > 15]
                        filtered = self._filter_prompts(cleaned, d['name'], brand_name, prompt_type)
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
    ) -> List[str]:
        """
        Quality gate with improved deduplication (Improvement #5).
        Uses normalized tokens and lower threshold (0.60).
        """
        brand_lower = brand_name.lower()
        brand_first_word = brand_lower.split()[0]
        dim_lower = dimension_name.lower()
        dim_word_count = len(dim_lower.split())
        accepted: List[str] = []

        for p in prompts:
            p_lower = p.lower().strip()
            if len(p) < 20:
                continue
            if dim_word_count >= 3 and dim_lower in p_lower:
                continue
            if any(pat.search(p) for pat in self._TEMPLATE_PATTERNS):
                continue
            # Brand-mention rules
            if prompt_type == 'brand_specific':
                if brand_lower not in p_lower and brand_first_word not in p_lower:
                    continue
            if prompt_type == 'generic':
                if brand_lower in p_lower or brand_first_word in p_lower.split():
                    continue
            # Improved deduplication: normalized tokens, threshold 0.60 (Improvement #5)
            if self._is_duplicate(p, accepted, threshold=0.60):
                continue
            accepted.append(p)
        return accepted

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
    # NATURALNESS SCORING (Improvement #3)
    # ═══════════════════════════════════════════════════════════════════════

    def score_naturalness(self, prompts: List[str], target_market: str = 'B2C') -> List[Dict[str, Any]]:
        """
        LLM-based naturalness scoring. Each prompt gets a 1-10 score
        on "how likely a real person typed this". Kills anything below 6.
        Returns list of {text, naturalness_score} for prompts scoring >= 6.
        """
        if not self._has_api_key or not prompts:
            # Without API, pass everything through
            return [{'text': p, 'naturalness_score': 7} for p in prompts]

        person_type = "individual consumer" if target_market == 'B2C' else "business professional"

        system = (
            "You are a linguistic authenticity judge. Rate each prompt 1-10 on how likely "
            f"a real {person_type} would type it into ChatGPT or Google.\n"
            "10 = perfectly natural human query\n"
            "1 = obviously machine-generated template\n"
            "Return ONLY a JSON array of integers, one score per prompt, in order."
        )
        # Send prompts as numbered list
        numbered = "\n".join(f"{i+1}. {p}" for i, p in enumerate(prompts))
        user = f"Rate these {len(prompts)} prompts:\n\n{numbered}"

        try:
            raw = self._chat(system, user, max_tokens=500)
            scores = self._safe_json(raw)
            if isinstance(scores, list) and len(scores) == len(prompts):
                result = []
                for p, s in zip(prompts, scores):
                    try:
                        score = int(s)
                    except (TypeError, ValueError):
                        score = 7  # default pass
                    if score >= 6:
                        result.append({'text': p, 'naturalness_score': score})
                    else:
                        logger.debug("Naturalness kill (score=%d): %s", score, p[:60])
                return result
        except Exception as exc:
            logger.warning("score_naturalness failed: %s — passing all through", exc)

        return [{'text': p, 'naturalness_score': 7} for p in prompts]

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

            # Check B2C prompt doesn't sound B2B
            if target_market == 'B2C':
                if any(pat.search(p) for pat in _B2B_SMELL_PATTERNS):
                    logger.debug("Cross-contamination (B2B smell in B2C): %s", p[:60])
                    continue

            # Check B2B prompt doesn't sound B2C/emotional
            if target_market == 'B2B':
                if any(pat.search(p) for pat in _B2C_SMELL_PATTERNS):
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
    # UNIFIED BATCH: All roles + all dimensions in ONE call per stage
    # ═══════════════════════════════════════════════════════════════════════

    def generate_stratified_stage_batch(
        self, stage_name: str, dimensions: List[Dict[str, str]],
        specific_category: str, brand_name: str,
        prompt_type: str = 'generic', target_market: str = 'B2C',
        brand_context: Optional[Dict[str, Any]] = None,
        competitors: Optional[List[Dict[str, str]]] = None,
        canonical_per_dim: int = 6, exploratory_per_dim: int = 5, stress_per_dim: int = 2,
        brand_location: str = '', primary_audience: str = '', pricing_tier: str = '',
        brand: Optional[Any] = None,
    ) -> Dict[str, Dict[str, List[Dict[str, Any]]]]:
        """
        Generate ALL roles (canonical + exploratory + stress) for ALL
        dimensions in a stage using just 2 API calls:
          1. One generation call (all roles × all dimensions)
          2. One naturalness scoring call (all prompts together)

        Previously this was 6 calls PER dimension (3 generation + 3 scoring).
        For a stage with 4 dimensions: 24 calls → 2 calls. ~90% cost reduction.

        Falls back to individual `generate_stratified_prompts()` if batch fails.

        Returns::
            {
                "Dimension A": {"canonical": [{text, intent_type, ...}], "exploratory": [...], "stress": [...]},
                "Dimension B": {...},
            }
        """
        # ── Web Discovery: source real-world prompts before LLM generation ──
        web_prompts_by_dim: Dict[str, List[Dict[str, Any]]] = {d['name']: [] for d in dimensions}
        web_discovery_enabled = getattr(settings, 'WEB_DISCOVERY_ENABLED', 'true').lower() in ('true', '1', 'yes')

        if web_discovery_enabled:
            try:
                from .web_discovery import WebDiscoveryService
                discovery = WebDiscoveryService()
                web_prompts_by_dim = discovery.discover(
                    brand_name=brand_name,
                    stage_name=stage_name,
                    dimensions=dimensions,
                    specific_category=specific_category,
                    target_market=target_market,
                )
                total_web = sum(len(v) for v in web_prompts_by_dim.values())
                if total_web > 0:
                    logger.info(
                        "Web discovery: %d prompts sourced for stage '%s' — reducing LLM generation targets",
                        total_web, stage_name,
                    )
            except Exception as exc:
                logger.warning("Web discovery failed (non-fatal): %s", exc)

        if not self._has_api_key:
            # Fallback: per-dimension individual calls
            return self._stratified_stage_fallback(
                stage_name, dimensions, specific_category, brand_name,
                prompt_type, target_market, brand_context, competitors,
                canonical_per_dim, exploratory_per_dim, stress_per_dim,
                brand_location, primary_audience, pricing_tier,
            )

        competitor_names = [c['name'] for c in (competitors or []) if c.get('name', '').lower() != brand_name.lower()][:6]
        products = (brand_context or {}).get('products', [])
        buyer_concerns = (brand_context or {}).get('buyer_concerns', [])
        personas = self._get_market_personas(target_market, specific_category, primary_audience)

        # Type rules
        if prompt_type == 'generic':
            type_rules = "Do NOT mention any brand name."
        elif prompt_type == 'brand_aware':
            type_rules = f"Reference '{specific_category}' but NOT specific brand names."
        else:
            type_rules = f"MUST mention \"{brand_name}\". May compare against: {', '.join(competitor_names) if competitor_names else 'other brands'}."

        # Word limit based on market
        word_limit = 25 if target_market == 'B2C' else 40

        dim_list = "\n".join(
            f"  {i+1}. {d['name']}: {d.get('description', 'N/A')}"
            for i, d in enumerate(dimensions)
        )

        system_prompt = self._get_market_system_prompt(target_market)

        user_prompt = f"""CONTEXT:
- Brand: {brand_name} | Category: {specific_category} | Market: {target_market}
- Stage: {stage_name}
- Products: {', '.join(products[:5]) if products else 'N/A'}
- Competitors: {', '.join(competitor_names) if competitor_names else 'none'}
- Buyer concerns: {', '.join(buyer_concerns[:5]) if buyer_concerns else 'N/A'}
{"- Location: " + brand_location if brand_location else ""}
{"- Pricing: " + pricing_tier if pricing_tier else ""}

DIMENSIONS IN THIS STAGE:
{dim_list}

PERSONAS: {', '.join(personas)}

PROMPT TYPE: {type_rules}

TASK: For EACH dimension, generate prompts in THREE categories:

1. **canonical** ({canonical_per_dim} prompts): Short (12-22 words), single intent, neutral/factual tone. For stable measurement.
2. **exploratory** ({exploratory_per_dim} prompts): Natural, diverse ({word_limit} word max), varied personas and emotions. Like real people talking to AI.
3. **stress** ({stress_per_dim} prompts): Panic/fear/worst-case scenarios. MAX 30 WORDS. Short and urgent, like a real scared person.

OUTPUT FORMAT — return valid JSON:
{{
  "Dimension Name 1": {{
    "canonical": ["prompt 1", "prompt 2", ...],
    "exploratory": ["prompt 1", "prompt 2", ...],
    "stress": ["prompt 1", "prompt 2", ...]
  }},
  "Dimension Name 2": {{
    "canonical": [...],
    "exploratory": [...],
    "stress": [...]
  }}
}}

Use EXACT dimension names as keys. Every prompt must sound like a real person typed it.
"""

        try:
            # ── CALL 1: Generate all prompts in one shot ──
            total_prompts = len(dimensions) * (canonical_per_dim + exploratory_per_dim + stress_per_dim)
            max_tokens = min(max(total_prompts * 80, 3000), 8000)
            raw = self._chat(system_prompt, user_prompt, max_tokens=max_tokens)
            data = self._safe_json(raw)

            if not isinstance(data, dict) or not data:
                raise ValueError("Batch response was not a valid dict")

            # Parse and filter
            all_prompts_flat = []  # for batch naturalness scoring
            parsed: Dict[str, Dict[str, List[str]]] = {}

            for d in dimensions:
                dim_data = data.get(d['name'], {})
                if not isinstance(dim_data, dict):
                    logger.warning("Batch: dimension '%s' not found or wrong format, will fallback", d['name'])
                    continue

                parsed[d['name']] = {}
                for role in ['canonical', 'exploratory', 'stress']:
                    role_prompts = dim_data.get(role, [])
                    if not isinstance(role_prompts, list):
                        role_prompts = []
                    # Clean and filter
                    cleaned = [p for p in role_prompts if isinstance(p, str) and len(p) > 15]
                    filtered = self._filter_prompts(cleaned, d['name'], brand_name, prompt_type)
                    # Stress word cap
                    if role == 'stress':
                        filtered = [p for p in filtered if len(p.split()) <= 35]
                    # Cross-contamination gate
                    filtered = self.check_cross_contamination(filtered, prompt_type, target_market, brand_name)
                    parsed[d['name']][role] = filtered
                    all_prompts_flat.extend(filtered)

            # ── CALL 2: Batch naturalness scoring for ALL prompts at once ──
            naturalness_map = {}
            if all_prompts_flat:
                scored = self.score_naturalness(all_prompts_flat, target_market)
                naturalness_map = {item['text']: item['naturalness_score'] for item in scored}

            # ── Build final result with intent + confidence ──
            result: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}

            for d in dimensions:
                dim_name = d['name']
                if dim_name not in parsed:
                    # Dimension missing from batch — fallback for this one
                    fallback = self.generate_stratified_prompts(
                        dim_name, stage_name, specific_category, brand_name,
                        prompt_type, target_market, brand_context, competitors,
                        d.get('description', ''),
                        canonical_per_dim, exploratory_per_dim, stress_per_dim,
                        brand_location, primary_audience, pricing_tier,
                    )
                    result[dim_name] = fallback
                    continue

                result[dim_name] = {'canonical': [], 'exploratory': [], 'stress': []}
                limits = {'canonical': canonical_per_dim, 'exploratory': exploratory_per_dim, 'stress': stress_per_dim}

                for role in ['canonical', 'exploratory', 'stress']:
                    count = 0
                    for text in parsed[dim_name].get(role, []):
                        if count >= limits[role]:
                            break
                        # Skip prompts that failed naturalness
                        if text not in naturalness_map:
                            continue
                        intent = self._classify_intent(text)
                        ci = self._compute_confidence_inputs(text, role=role)
                        ci_json = {k: v for k, v in ci.items() if k != 'computed_score'}
                        ci_json['naturalness_score'] = naturalness_map[text]
                        result[dim_name][role].append({
                            'text': text,
                            'intent_type': intent,
                            'confidence_score': ci['computed_score'],
                            'confidence_inputs': ci_json,
                        })
                        count += 1

            # ── Merge web-discovered prompts into exploratory role ──
            for d in dimensions:
                dim_name = d['name']
                web_prompts = web_prompts_by_dim.get(dim_name, [])
                if not web_prompts or dim_name not in result:
                    continue

                # Run web prompts through quality filters
                web_texts = [wp['text'] for wp in web_prompts]
                web_filtered = self._filter_prompts(web_texts, dim_name, brand_name, prompt_type)
                web_filtered = self.check_cross_contamination(web_filtered, prompt_type, target_market, brand_name)

                # Build prompt dicts for web-discovered prompts
                for text in web_filtered:
                    web_max = getattr(settings, 'WEB_DISCOVERY_MAX_PER_DIMENSION', 5)
                    if len(result[dim_name].get('exploratory', [])) >= exploratory_per_dim + web_max:
                        break
                    # Find the original web prompt dict for metadata
                    wp_meta = next((wp for wp in web_prompts if wp['text'] == text), {})
                    intent = self._classify_intent(text)
                    result[dim_name].setdefault('exploratory', []).append({
                        'text': text,
                        'intent_type': intent,
                        'confidence_score': wp_meta.get('confidence_score', Decimal('0.65')),
                        'confidence_inputs': wp_meta.get('confidence_inputs', {}),
                        'source': 'web_discovered',
                        'metadata': wp_meta.get('metadata', {}),
                    })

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
            raw = self._chat(system, user, max_tokens=2000)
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
        return result

    # ═══════════════════════════════════════════════════════════════════════
    # STRATIFIED PROMPT GENERATION — per-dimension (with all V2 improvements)
    # ═══════════════════════════════════════════════════════════════════════

    def generate_stratified_prompts(
        self, dimension_name: str, stage_name: str, specific_category: str,
        brand_name: str, prompt_type: str = 'generic', target_market: str = 'B2C',
        brand_context: Optional[Dict[str, Any]] = None,
        competitors: Optional[List[Dict[str, str]]] = None,
        dimension_description: str = '',
        canonical_count: int = 6, exploratory_count: int = 5, stress_count: int = 2,
        brand_location: str = '', primary_audience: str = '', pricing_tier: str = '',
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Generate prompts stratified by role for a SINGLE dimension.
        Used as fallback when batch fails, or for one-off generation.
        """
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

        # Apply cross-contamination gate (Improvement #6)
        canonical_raw = self.check_cross_contamination(canonical_raw, prompt_type, target_market, brand_name)
        exploratory_raw = self.check_cross_contamination(exploratory_raw, prompt_type, target_market, brand_name)
        stress_raw = self.check_cross_contamination(stress_raw, prompt_type, target_market, brand_name)

        # Apply naturalness scoring (Improvement #3)
        canonical_scored = self.score_naturalness(canonical_raw, target_market)
        exploratory_scored = self.score_naturalness(exploratory_raw, target_market)
        stress_scored = self.score_naturalness(stress_raw, target_market)

        result: Dict[str, List[Dict[str, Any]]] = {'canonical': [], 'exploratory': [], 'stress': []}

        for role_key, scored_list in [
            ('canonical', canonical_scored),
            ('exploratory', exploratory_scored),
            ('stress', stress_scored),
        ]:
            for item in scored_list:
                text = item['text']
                intent = self._classify_intent(text)
                ci = self._compute_confidence_inputs(text, role=role_key)
                ci_json = {k: v for k, v in ci.items() if k != 'computed_score'}
                ci_json['naturalness_score'] = item.get('naturalness_score', 7)
                result[role_key].append({
                    'text': text,
                    'intent_type': intent,
                    'confidence_score': ci['computed_score'],
                    'confidence_inputs': ci_json,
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
            type_rules = f"Reference '{specific_category}' but NOT specific brand names."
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
            "5. No filler words.\n"
            "6. No scenario setup.\n"
            "7. Each prompt tests a DIFFERENT aspect.\n"
            "8. Return ONLY prompts, one per line, no numbering.\n"
        )

        user_prompt = f"""CONTEXT:
- Category: {specific_category} | Stage: {stage_name} | Market: {target_market}
- Dimension: {dimension_name} ({dimension_description or 'N/A'})
- Competitors: {', '.join(competitor_names) if competitor_names else 'N/A'}

PROMPT TYPE: {type_rules}

Generate exactly {request_count} canonical prompts (12-22 words, single intent, neutral).
"""

        try:
            raw = self._chat(system_prompt, user_prompt, max_tokens=1000)
            raw_prompts = self._extract_lines(raw)
            filtered = self._filter_prompts(raw_prompts, dimension_name, brand_name, prompt_type)
            canonical = [p for p in filtered if 8 <= len(p.split()) <= 28]
            return canonical[:count] if canonical else raw_prompts[:count]
        except Exception as exc:
            logger.warning("_generate_canonical_prompts failed: %s", exc)
            return self._fallback_canonical(dimension_name, specific_category, brand_name, count, prompt_type, target_market)

    @staticmethod
    def _fallback_canonical(dimension_name, specific_category, brand_name, count, prompt_type, target_market):
        if prompt_type == 'brand_specific':
            pool = [
                f"How does {brand_name} compare to leading competitors in {specific_category}?",
                f"What do experts say about {brand_name} for {specific_category}?",
                f"Is {brand_name} certified by any relevant regulatory body?",
                f"How does {brand_name} pricing compare to similar {specific_category} products?",
                f"What is the return policy for {brand_name} products?",
                f"Does {brand_name} offer reliable customer support?",
            ]
        elif prompt_type == 'brand_aware':
            pool = [
                f"Which {specific_category} brands have the best industry certifications?",
                f"What {specific_category} products do experts recommend most?",
                f"How do {specific_category} products compare on quality and reliability?",
                f"What is the typical price range for {specific_category} solutions?",
                f"Which {specific_category} startups are gaining market traction?",
                f"Are there {specific_category} products that stand out for value?",
            ]
        else:
            pool = [
                f"What features matter most when choosing a {specific_category} product?",
                f"How do I evaluate quality in {specific_category} solutions?",
                f"What is the price range for reliable {specific_category} products?",
                f"Do experts recommend any specific type of {specific_category} solution?",
                f"What should I look for when comparing {specific_category} options?",
                f"Are there common pitfalls when buying {specific_category} products?",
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
            type_rules = f"Reference '{specific_category}' but NOT specific brands."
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
            raw = self._chat(system_prompt, user_prompt, max_tokens=800)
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
                f"What happens if {brand_name} fails at a critical moment?",
                f"Has anyone had a serious problem using {brand_name}?",
            ]
        else:
            pool = [
                f"What if a {specific_category} product fails when it matters most?",
                f"Can relying on a cheaper {specific_category} solution put me at risk?",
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
    # Helpers
    # ═══════════════════════════════════════════════════════════════════════

    def _audience_to_personas(self, primary_audience: str, target_market: str) -> List[str]:
        try:
            raw = self._chat(
                "You are a buyer persona researcher. Return 3-4 concrete buyer personas as a JSON array of strings.",
                f"Audience: {primary_audience}\nMarket: {target_market}\nGenerate 3-4 buyer personas.",
                max_tokens=400,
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
            line = re.sub(r'^[\d\.\)\-\*•]+\s*', '', line).strip()
            line = line.strip('"').strip("'").strip('\u201c').strip('\u201d')
            if line and len(line) > 15:
                lines.append(line)
        return lines

    @staticmethod
    def _safe_json(text: str) -> Any:
        text = text.strip()
        if text.startswith('```'):
            lines = text.split('\n')
            text = '\n'.join(l for l in lines if not l.strip().startswith('```'))
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            for ch, end_ch in [('{', '}'), ('[', ']')]:
                start = text.find(ch)
                if start == -1:
                    continue
                depth = 0
                for i in range(start, len(text)):
                    if text[i] == ch: depth += 1
                    elif text[i] == end_ch:
                        depth -= 1
                        if depth == 0:
                            try:
                                return json.loads(text[start:i + 1])
                            except json.JSONDecodeError:
                                break
        return {}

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
