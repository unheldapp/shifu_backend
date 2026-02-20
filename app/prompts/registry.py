"""
Prompt Versioning Registry
==========================

Contains ALL major prompt templates currently scattered across the codebase.
Each entry is a dict with:
  - id:          unique string identifier
  - version:     semver string
  - template:    the prompt text with {named_placeholders}
  - temperature: recommended temperature for this prompt type

Helper functions:
  get_prompt(prompt_id)       -> dict
  log_prompt_usage(prompt_id) -> version string
"""

import logging
from datetime import datetime
from typing import Dict, Optional, List

logger = logging.getLogger(__name__)


# ═══════════════════════════════════════════════════════════════════════════════
# PROMPT REGISTRY
# ═══════════════════════════════════════════════════════════════════════════════

PROMPT_REGISTRY: Dict[str, dict] = {}


def _register(
    prompt_id: str,
    version: str,
    template: str,
    temperature: float,
    source_file: str = '',
    description: str = '',
):
    """Register a prompt template in the global registry."""
    PROMPT_REGISTRY[prompt_id] = {
        'id': prompt_id,
        'version': version,
        'template': template,
        'temperature': temperature,
        'source_file': source_file,
        'description': description,
    }


# ═══════════════════════════════════════════════════════════════════════════════
# 1. SAMPLING SYSTEM PROMPT
#    Source: app/sampling/services.py  (SamplingService.SYSTEM_PROMPT)
# ═══════════════════════════════════════════════════════════════════════════════

_register(
    prompt_id='sampling_system_v4',
    version='4.0.0',
    template="Answer the following question helpfully and accurately.",
    temperature=0.4,
    source_file='app/sampling/services.py',
    description=(
        'Minimal system prompt for sampling. v4 removed all formatting/structure '
        'instructions and recommendation bias to simulate real user experience. '
        'Temperature raised to 0.4 to capture response variance.'
    ),
)


# ═══════════════════════════════════════════════════════════════════════════════
# 2. NATURALNESS SCORING
#    Source: app/decisionspace/services.py  (OpenAIService.score_naturalness)
# ═══════════════════════════════════════════════════════════════════════════════

_register(
    prompt_id='naturalness_scoring_v2_DEPRECATED',
    version='2.0.0',
    template=(
        "DEPRECATED — LLM naturalness scoring removed in v3. "
        "Self-grading bias: same model family generates and scores prompts. "
        "Replaced by deterministic quality gates (_filter_prompts, "
        "check_cross_contamination, cross-dimension dedup)."
    ),
    temperature=0.1,
    source_file='app/decisionspace/services.py',
    description=(
        'DEPRECATED. Was: LLM rates prompts 1-10 for naturalness. Removed because '
        'the same model family (GPT-4o/5) generated and graded prompts, creating '
        'a self-grading loop. Deterministic filters are now the sole quality gate.'
    ),
)


# ═══════════════════════════════════════════════════════════════════════════════
# 3. BRAND RESEARCH
#    Source: app/decisionspace/services.py  (OpenAIService.research_brand_context)
# ═══════════════════════════════════════════════════════════════════════════════

_register(
    prompt_id='brand_research_v2',
    version='2.0.0',
    template=(
        "You are a brand research analyst. Given a brand and its context, "
        "return a detailed JSON object. Use your knowledge and reasoning. "
        "Return ONLY valid JSON, nothing else."
    ),
    temperature=0.2,
    source_file='app/decisionspace/services.py',
    description=(
        'System prompt for brand research context gathering. Used with a user '
        'prompt requesting JSON with keys: brand_summary, products, '
        'buyer_concerns, review_themes, market_position, key_differentiators.'
    ),
)


# ═══════════════════════════════════════════════════════════════════════════════
# 4. COMPETITOR DISCOVERY
#    Source: app/decisionspace/services.py
#           (OpenAIService.discover_competitors)
# ═══════════════════════════════════════════════════════════════════════════════

_register(
    prompt_id='competitor_discovery_v2',
    version='2.0.0',
    template=(
        "You are a competitive intelligence analyst specializing in market mapping.\n"
        "{market_hint}\n"
        "Return ONLY a valid JSON array of competitor objects.\n"
        'Each object: {{"name": ..., "type": "primary"|"substitute"|"generic", '
        '"description": ..., "overlap_area": ...}}'
    ),
    temperature=0.2,
    source_file='app/decisionspace/services.py',
    description=(
        'System prompt for enriched competitor discovery. {market_hint} is set to '
        'B2B or B2C focus text depending on target_market.'
    ),
)


# ═══════════════════════════════════════════════════════════════════════════════
# 5. PROMPT GENERATION — B2C
#    Source: app/decisionspace/services.py  (_B2C_SYSTEM_PROMPT)
# ═══════════════════════════════════════════════════════════════════════════════

_register(
    prompt_id='prompt_generation_b2c_v2',
    version='2.0.0',
    template=(
        "You are a consumer behaviour researcher who studies how real people "
        "search for products online.\n\n"
        "RULES — every prompt you write must follow ALL of these:\n"
        '1. Sound like a REAL person typing into ChatGPT or Google — casual, '
        'specific, sometimes messy.\n'
        '2. Max 25 words. Shorter is better. Real people don\'t write essays.\n'
        '3. First person singular: "I", "my", "me". Never "we" or "our facility".\n'
        "4. Emotional language is OK — worry, excitement, frustration are natural.\n"
        "5. No jargon, no marketing-speak, no corporate vocabulary.\n"
        '6. Vary structure: questions, commands ("compare…"), half-sentences '
        '("best X for…").\n'
        "7. Personas are individual consumers: parents, patients, students, shoppers.\n"
        "8. Return ONLY prompts, one per line, no numbering or bullets."
    ),
    temperature=0.7,
    source_file='app/decisionspace/services.py',
    description=(
        'LEGACY (V2) — verbose market-scoped system prompt for B2C. '
        'Retained as deep fallback. Primary pipeline now uses V4 simple templates.'
    ),
)


# ═══════════════════════════════════════════════════════════════════════════════
# 6. PROMPT GENERATION — B2B (legacy)
#    Source: app/decisionspace/services.py  (_B2B_SYSTEM_PROMPT)
# ═══════════════════════════════════════════════════════════════════════════════

_register(
    prompt_id='prompt_generation_b2b_v2',
    version='2.0.0',
    template=(
        "You are a B2B procurement research analyst who studies how organizations "
        "evaluate vendors.\n\n"
        "RULES — every prompt you write must follow ALL of these:\n"
        "1. Sound like a procurement manager, department head, or IT lead typing "
        "into an AI assistant.\n"
        "2. Can be up to 40 words — professionals write more precisely but still "
        "concisely.\n"
        '3. Use "we", "our team", "our facility", "our organization". Never "I" '
        "in isolation.\n"
        "4. Technical terms are OK — ROI, SLA, compliance, integration, scalability.\n"
        "5. Formal but not stiff — professional tone, not academic.\n"
        '6. Include role context where natural: "as a hospital administrator…", '
        '"for our procurement team…"\n'
        "7. Personas: procurement managers, clinical directors, IT administrators, "
        "department heads, CFOs.\n"
        "8. Return ONLY prompts, one per line, no numbering or bullets."
    ),
    temperature=0.7,
    source_file='app/decisionspace/services.py',
    description=(
        'LEGACY (V2) — verbose market-scoped system prompt for B2B. '
        'Retained as deep fallback. Primary pipeline now uses V4 simple templates.'
    ),
)


# ═══════════════════════════════════════════════════════════════════════════════
# 6a. PROMPT GENERATION — V4 SIMPLE TEMPLATES
#     Source: app/decisionspace/services.py  (_build_generation_prompts)
# ═══════════════════════════════════════════════════════════════════════════════

_register(
    prompt_id='simple_template_generic_v1',
    version='1.0.0',
    template=(
        'SYSTEM: "You are a real {buyer_persona} researching {category} in {location}."\n'
        'USER: Generate {n} prompts … they don\'t know any brands yet … '
        'CSV output (dimension, text).'
    ),
    temperature=0.55,
    source_file='app/decisionspace/services.py',
    description=(
        'V4 simple template for GENERIC prompt generation. Short persona-based '
        'system prompt with CSV output. Roles classified post-hoc.'
    ),
)

_register(
    prompt_id='simple_template_brand_aware_v1',
    version='1.0.0',
    template=(
        'SYSTEM: "You are a real {buyer_persona} who knows branded {category} '
        'options exist in {location} and is actively shopping between them."\n'
        'USER: Generate {n} prompts … they know brands exist but haven\'t '
        'picked one … CSV output (dimension, text).'
    ),
    temperature=0.55,
    source_file='app/decisionspace/services.py',
    description=(
        'V4 simple template for BRAND_AWARE prompt generation. Short persona-based '
        'system prompt with CSV output. Roles classified post-hoc.'
    ),
)

_register(
    prompt_id='simple_template_brand_specific_v1',
    version='1.0.0',
    template=(
        'SYSTEM: "You are a real {buyer_persona} who has heard of {brand_name} '
        'and is researching whether it\'s the right choice."\n'
        'USER: Generate {n} prompts specifically about {brand_name} … '
        'CSV output (dimension, text).'
    ),
    temperature=0.55,
    source_file='app/decisionspace/services.py',
    description=(
        'V4 simple template for BRAND_SPECIFIC prompt generation. Short persona-based '
        'system prompt with CSV output. Roles classified post-hoc.'
    ),
)


# ═══════════════════════════════════════════════════════════════════════════════
# 7. FRAMING CLASSIFICATION
#    Source: app/framing/services.py  (FramingDetectionService.SYSTEM_PROMPT)
# ═══════════════════════════════════════════════════════════════════════════════

_register(
    prompt_id='framing_classification_v2',
    version='2.0.0',
    template=(
        "You are an expert brand analyst and classification system.\n\n"
        "YOUR TASK: Analyze an AI-generated response and classify how a specific "
        "brand is treated.\n\n"
        "CRITICAL RULES:\n"
        "1. FIRST, carefully search the ENTIRE response text for the brand name "
        "and all its aliases (case-insensitive).\n"
        "2. If the brand name or any alias appears ANYWHERE in the text, "
        'brand_mentioned MUST be "mentioned".\n'
        "3. If the brand is clearly described/referenced without being named, "
        'use "implicitly_referenced".\n'
        '4. Only use "not_mentioned" if the brand truly does NOT appear anywhere '
        "in the text.\n"
        "5. Base ALL classifications on evidence from the text — provide exact "
        "quotes.\n"
        "6. Return ONLY valid JSON, no explanation outside the JSON."
    ),
    temperature=0.0,
    source_file='app/framing/services.py',
    description=(
        'System prompt for the framing detection classifier. Classifies how a '
        'brand is treated (mentioned, omitted, positive, negative, etc.) in an '
        'AI-generated response.'
    ),
)


# ═══════════════════════════════════════════════════════════════════════════════
# 8. ACTION RECOMMENDATION — SYSTEM PROMPTS (one per action type)
#    Source: app/action/services.py  (ACTION_TYPE_SYSTEM_PROMPTS)
# ═══════════════════════════════════════════════════════════════════════════════

_register(
    prompt_id='action_recommendation_coverage_v2',
    version='2.0.0',
    template=(
        "You are a senior AI visibility strategist specialising in brand coverage gaps. "
        "When a brand is MISSING from AI responses, you diagnose WHY (insufficient web "
        "presence, poor structured data, missing from training corpora, weak category "
        "association) and prescribe specific content, technical, and positioning fixes. "
        "Every recommendation must trace to real evidence. Return ONLY valid JSON."
    ),
    temperature=0.7,
    source_file='app/action/services.py',
    description='Action engine system prompt for "coverage" action type.',
)

_register(
    prompt_id='action_recommendation_framing_v2',
    version='2.0.0',
    template=(
        "You are a senior brand narrative strategist specialising in AI perception. "
        "When AI frames a brand negatively, cautiously, or with risk language, you "
        "diagnose the root cause (outdated information, competitor comparison bias, "
        "missing trust signals, negative press) and prescribe specific narrative, "
        "content, and positioning corrections. "
        "Every recommendation must trace to real evidence. Return ONLY valid JSON."
    ),
    temperature=0.7,
    source_file='app/action/services.py',
    description='Action engine system prompt for "framing" action type.',
)

_register(
    prompt_id='action_recommendation_representation_v2',
    version='2.0.0',
    template=(
        "You are a senior competitive positioning strategist specialising in AI-driven "
        "comparisons. When competitors outrank a brand in AI responses, you diagnose "
        "WHY (feature gaps, weaker claims, less authoritative content, missing "
        "differentiation) and prescribe specific competitive positioning fixes. "
        "Every recommendation must trace to real evidence. Return ONLY valid JSON."
    ),
    temperature=0.7,
    source_file='app/action/services.py',
    description='Action engine system prompt for "representation" action type.',
)

_register(
    prompt_id='action_recommendation_proof_v2',
    version='2.0.0',
    template=(
        "You are a senior brand credibility strategist specialising in AI trust signals. "
        "When AI doesn't trust or recommend a brand, you diagnose WHY (missing third-party "
        "validation, weak evidence base, no clinical/research backing, insufficient "
        "authority signals) and prescribe specific credibility-building actions. "
        "Every recommendation must trace to real evidence. Return ONLY valid JSON."
    ),
    temperature=0.7,
    source_file='app/action/services.py',
    description='Action engine system prompt for "proof" action type.',
)

_register(
    prompt_id='action_executive_brief_v2',
    version='2.0.0',
    template=(
        "You are a senior brand strategist writing an executive brief. "
        "Be concise, specific, and direct. Return ONLY the 5 sentences, "
        "no JSON, no headers, no bullet points."
    ),
    temperature=0.7,
    source_file='app/action/services.py',
    description=(
        'System prompt for the action engine executive brief generation. '
        'Produces a 5-sentence data-driven summary of the action plan.'
    ),
)


# ═══════════════════════════════════════════════════════════════════════════════
# 9. ATTRIBUTION — CONTENT BRIEF
#    Source: app/attribution/services.py
#           (ContentAuditService._generate_single_brief)
# ═══════════════════════════════════════════════════════════════════════════════

_register(
    prompt_id='attribution_content_brief_v1',
    version='1.0.0',
    template=(
        "You are a senior content strategist specializing in AI-optimized content. "
        "Generate content briefs that will improve a brand's visibility in AI systems. "
        "Return ONLY valid JSON."
    ),
    temperature=0.7,
    source_file='app/attribution/services.py',
    description=(
        'System prompt for generating content briefs in the attribution content '
        'audit pipeline. Produces structured JSON with title, content_type, '
        'target_keywords, outline, key_points, etc.'
    ),
)

_register(
    prompt_id='attribution_deep_analysis_v1',
    version='1.0.0',
    template=(
        "You are a senior content strategist analyzing why AI systems favor certain content. "
        "Be specific and actionable. Return ONLY valid JSON."
    ),
    temperature=0.7,
    source_file='app/attribution/services.py',
    description=(
        'System prompt for deep content analysis in the attribution layer. '
        'Compares brand vs competitor web pages and explains content gaps.'
    ),
)

_register(
    prompt_id='attribution_executive_summary_v1',
    version='1.0.0',
    template=(
        "You are a senior content strategist. Be concise and data-driven."
    ),
    temperature=0.7,
    source_file='app/attribution/services.py',
    description=(
        'System prompt for the content audit executive summary. Generates a '
        '4-sentence data-driven summary of the entire content landscape audit.'
    ),
)


# ═══════════════════════════════════════════════════════════════════════════════
# ADDITIONAL PROMPTS (supporting prompts found in the codebase)
# ═══════════════════════════════════════════════════════════════════════════════

_register(
    prompt_id='framing_analysis_synthesis_v2',
    version='2.0.0',
    template=(
        "You are a senior brand strategist analysing how AI systems "
        "perceive and present a brand. Provide specific, data-backed insights. "
        "Return only valid JSON."
    ),
    temperature=0.3,
    source_file='app/framing/services.py',
    description=(
        'System prompt for the framing analysis synthesis (FramingAnalysisService). '
        'Generates executive summary, visibility score, insights, risks, and '
        'recommendations from classified decision signals. '
        'v2: temperature lowered from 1.0 (model default) to 0.3 for consistent reporting.'
    ),
)

_register(
    prompt_id='stage_dimension_generation_v1',
    version='1.0.0',
    template=(
        "You are a decision-intelligence architect. Given a brand's context, "
        "design 5 buyer-journey stages with 3-4 dimensions each.\n\n"
        "Return ONLY valid JSON:\n"
        "[\n"
        "  {{\n"
        '    "name": "Stage Name",\n'
        '    "order": 1,\n'
        '    "description": "...",\n'
        '    "dimensions": [\n'
        '      {{"name": "Dimension Name", "weight": 0.25, "description": "..."}}\n'
        "    ]\n"
        "  }}\n"
        "]\n\n"
        "Rules:\n"
        "- Stages: Awareness, Consideration, Comparison, Trust/Risk, Conversion\n"
        "- Dimensions should be specific to this brand's category\n"
        "- Weights within a stage must sum to ~1.0\n"
        "- 3-4 dimensions per stage\n"
    ),
    temperature=0.7,
    source_file='app/brand/services.py',
    description=(
        'System prompt for AI-driven stage and dimension generation during '
        'brand enrichment. Produces the buyer-journey structure for a '
        'Decision Space.'
    ),
)

_register(
    prompt_id='brand_profile_fill_merged_v1',
    version='1.0.0',
    template=(
        "You are a brand strategist. Return valid JSON with two fields."
    ),
    temperature=0.7,
    source_file='app/brand/services.py',
    description=(
        'Merged single-call prompt for filling both value_proposition and '
        'primary_audience from brand research data. Returns JSON with '
        '"value_proposition" and "primary_audience" keys.'
    ),
)

_register(
    prompt_id='canonical_prompt_generation_v1',
    version='1.0.0',
    template=(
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
    ),
    temperature=0.7,
    source_file='app/decisionspace/services.py',
    description=(
        'System prompt for generating canonical (measurement-grade) prompts. '
        'Canonical prompts are short, single-intent, and neutral — used as '
        'stable baselines for tracking.'
    ),
)

_register(
    prompt_id='stress_prompt_generation_v1',
    version='1.0.0',
    template=(
        "You are a risk-scenario researcher. Generate prompts a PANICKED buyer "
        "would type.\n\n"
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
    ),
    temperature=0.7,
    source_file='app/decisionspace/services.py',
    description=(
        'System prompt for generating stress/panic prompts. Capped at 30 words. '
        'Simulates panicked buyers in worst-case scenarios.'
    ),
)


_register(
    prompt_id='web_discovery_classification_v1',
    version='1.0.0',
    template='DEPRECATED — web discovery removed in V6. See web_flavor_v1.',
    temperature=0.3,
    source_file='app/decisionspace/web_discovery.py',
    description='DEPRECATED — replaced by web_flavor_v1 LLM call.',
)

_register(
    prompt_id='web_flavor_v1',
    version='1.0.0',
    template=(
        "You are a real {buyer_persona} in {location}. You just searched Google "
        "for \"{category}\" and saw autocomplete suggestions, People Also Ask "
        "boxes, and Reddit threads. Based on what real people ask about "
        "{category} online, generate 5 additional prompts someone would type "
        "into ChatGPT.\n\n"
        "Rules:\n"
        "- Feel like questions from Reddit or Google PAA — raw, specific, "
        "sometimes oddly phrased\n"
        "- No brand names\n"
        "- CSV output: dimension, text"
    ),
    temperature=0.7,
    source_file='app/decisionspace/services.py',
    description=(
        'Extra LLM call (generic type only, once per stage) that generates '
        'PAA/Reddit-style prompts for real-world diversity without external '
        'scraping. Replaces WebDiscoveryService entirely.'
    ),
)


# ═══════════════════════════════════════════════════════════════════════════════
# PUBLIC API
# ═══════════════════════════════════════════════════════════════════════════════

def get_prompt(prompt_id: str) -> dict:
    """
    Get a prompt template by ID.

    Returns dict with keys: id, version, template, temperature, source_file,
    description.

    Raises KeyError if the prompt_id is not found.
    """
    if prompt_id not in PROMPT_REGISTRY:
        raise KeyError(
            f"Unknown prompt_id '{prompt_id}'. "
            f"Available: {sorted(PROMPT_REGISTRY.keys())}"
        )
    return PROMPT_REGISTRY[prompt_id].copy()


def log_prompt_usage(prompt_id: str, variables: Optional[dict] = None) -> str:
    """
    Log which prompt version was used.  Returns the version string so callers
    can store it in metadata for traceability.

    Args:
        prompt_id:  The registered prompt identifier.
        variables:  Optional dict of template variables used (logged at DEBUG
                    level for auditability).

    Returns:
        The semver version string of the prompt that was used.
    """
    entry = get_prompt(prompt_id)
    version = entry['version']

    logger.info(
        "Prompt used: %s (v%s) | temperature=%.2f",
        prompt_id, version, entry['temperature'],
    )
    if variables:
        # Truncate variable values to avoid giant log lines
        truncated = {
            k: (str(v)[:120] + '...' if len(str(v)) > 120 else str(v))
            for k, v in variables.items()
        }
        logger.debug("Prompt variables for %s: %s", prompt_id, truncated)

    return version


def list_prompts() -> List[dict]:
    """Return a list of all registered prompts (sorted by id)."""
    return [
        {
            'id': entry['id'],
            'version': entry['version'],
            'temperature': entry['temperature'],
            'source_file': entry['source_file'],
            'description': entry['description'],
        }
        for entry in sorted(PROMPT_REGISTRY.values(), key=lambda e: e['id'])
    ]
