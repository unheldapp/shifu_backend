"""
Category Extraction Service — the heart of category-first intelligence.

Unlike the brand-centric ResponseIntelligenceService (app/intelligence/services.py),
this service extracts ALL brands mentioned in AI responses without targeting any
specific brand. Given a CategoryScanExecution with response_text from an AI
response about a product category, it extracts:

  1. All brand mentions — names, positions, counts, context sentences
  2. Adjectives per brand — descriptive words ("affordable", "premium")
  3. Features/ingredients per brand — product features ("niacinamide", "SPF 50")
  4. Problems addressed per brand — issues solved ("acne", "dark spots")
  5. Trust signals per brand — credibility markers ("FDA-approved")
  6. Sentiment per brand — positive/negative/neutral/mixed
  7. Role per brand — recommended/compared/warned_against/listed
  8. Recommendation order — which brand appears first in ranked lists
  9. Citations — URLs, sources, academic references

Architecture: hybrid two-layer extraction.
  Layer 1 — Deterministic (fast, cheap, always runs): regex + heuristics
  Layer 2 — LLM Structured (deeper, ~$0.0003/call): gpt-4o-mini JSON extraction
"""

import json
import logging
import re
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

from django.conf import settings

from app.shared.sentiment import POSITIVE_WORDS as _SHARED_POSITIVE, NEGATIVE_WORDS as _SHARED_NEGATIVE
from app.shared.brand_filter import (
    discover_brands as _smart_discover_brands,
    get_non_brand_words,
    make_apostrophe_aware_pattern,
)
from app.shared.data.loader import (
    load_category_data,
    get_known_brands,
    get_stopwords,
    is_known_brand,
    normalize_brand_name,
    filter_potential_brands,
)

logger = logging.getLogger(__name__)


class CategoryExtractionService:
    """
    Extracts all brands and entities from category scan responses.

    Two-layer hybrid approach:
      Layer 1 — Deterministic: regex brand matching, sentiment, citations, roles
      Layer 2 — LLM Structured: adjectives, features, problems, trust signals

    Usage:
        service = CategoryExtractionService()

        # Single execution
        mentions = service.extract_from_execution(execution, category_profile)

        # Entire scan (parallel)
        total = service.extract_from_scan(scan, use_llm=True, max_workers=10)
    """

    POSITIVE_WORDS = _SHARED_POSITIVE
    NEGATIVE_WORDS = _SHARED_NEGATIVE

    # Feature extraction patterns — same as ResponseIntelligenceService
    FEATURE_PATTERNS = [
        r'{brand}\s+is\s+known\s+for\s+(.+?)(?:\.|,|;|$)',
        r'{brand}\s+offers\s+(.+?)(?:\.|,|;|$)',
        r'{brand}\s+provides\s+(.+?)(?:\.|,|;|$)',
        r'{brand}\s+excels\s+at\s+(.+?)(?:\.|,|;|$)',
        r"{brand}'s\s+(.+?)(?:\s+is|\s+are|\.|,|;|$)",
        r'key\s+feature\s+of\s+{brand}\s+is\s+(.+?)(?:\.|,|;|$)',
        r'{brand}\s+contains\s+(.+?)(?:\.|,|;|$)',
        r'{brand}\s+includes\s+(.+?)(?:\.|,|;|$)',
        r'{brand}\s+features\s+(.+?)(?:\.|,|;|$)',
        r'{brand}\s+uses\s+(.+?)(?:\.|,|;|$)',
        r'{brand}\s+has\s+(.+?)(?:\.|,|;|$)',
        r'{brand}\s+with\s+(.+?)(?:\.|,|;|$)',
    ]

    # Known authoritative sources for citation extraction
    KNOWN_SOURCES = {
        'WHO': 'World Health Organization',
        'FDA': 'FDA',
        'CDC': 'CDC',
        'EPA': 'EPA',
        'NIH': 'NIH',
        'EMA': 'European Medicines Agency',
        'Reuters': 'Reuters',
        'AP News': 'AP News',
        'Bloomberg': 'Bloomberg',
        'Forbes': 'Forbes',
        'Mayo Clinic': 'Mayo Clinic',
        'WebMD': 'WebMD',
        'Gartner': 'Gartner',
        'McKinsey': 'McKinsey',
        'Forrester': 'Forrester',
        'Statista': 'Statista',
        'Consumer Reports': 'Consumer Reports',
        'Wirecutter': 'Wirecutter',
        'Good Housekeeping': 'Good Housekeeping',
        'Allure': 'Allure',
        'Healthline': 'Healthline',
        'Cleveland Clinic': 'Cleveland Clinic',
        'Harvard Health': 'Harvard Health',
        'NCBI': 'NCBI',
        'PubMed': 'PubMed',
    }

    # Study / academic citation patterns
    STUDY_PATTERNS = [
        r'(?:published in|according to a study in|a \d{4} study (?:by|in|from))\s+([^,.\n]+)',
        r'(?:research (?:by|from|published in))\s+([^,.\n]+)',
        r'(?:journal of|The Lancet|Nature|BMJ|JAMA|Science)\b',
    ]

    # LLM system prompt for structured extraction (v2 — includes sentiment + role)
    _LLM_SYSTEM_PROMPT = (
        "You are a brand intelligence analyst. Extract all brand/product mentions "
        "from the given AI response about {category_name}.\n\n"
        "For each brand found, provide:\n"
        "- brand_name: normalized brand name (company or product brand ONLY — "
        "do NOT include section headings, ingredient names, nutrients, or generic terms)\n"
        "- adjectives: descriptive words used for this brand\n"
        "- features: product features, ingredients, or technologies mentioned\n"
        "- problems_addressed: problems or concerns this brand addresses\n"
        "- trust_signals: credibility markers (e.g., 'dermatologist-recommended', "
        "'FDA-approved', 'clinically tested')\n"
        "- sentiment: overall sentiment toward this brand in the text. "
        "Must be one of: 'positive', 'negative', 'neutral', 'mixed'. "
        "Consider negation (e.g., 'not effective' = negative), hedging, and context.\n"
        "- role: the brand's role in the response. Must be one of: "
        "'recommended' (explicitly recommended or top pick), "
        "'compared' (mentioned alongside others for comparison), "
        "'warned_against' (cautioned about or discouraged), "
        "'listed' (simply mentioned without strong opinion)\n\n"
        "Respond ONLY in JSON: "
        '{{\"brands\": [{{\"brand_name\": \"...\", \"adjectives\": [...], '
        '\"features\": [...], \"problems_addressed\": [...], \"trust_signals\": [...], '
        '\"sentiment\": \"...\", \"role\": \"...\"}}]}}'
    )

    def __init__(self):
        self._client = None  # lazy OpenAI client
        self._category_cache = {}  # cache for loaded category registries

    @property
    def client(self):
        """Lazy OpenAI client initialization."""
        if self._client is None:
            from openai import OpenAI
            self._client = OpenAI(api_key=settings.OPENAI_API_KEY)
        return self._client

    def _get_category_slug(self, category_name):
        """
        Convert category name to slug format for registry lookup.
        
        Examples:
            "Face Moisturizers (India)" -> "face-moisturizers-india"
            "Consumer Health Supplements" -> "consumer-health-supplements"
        """
        if not category_name:
            return None
        
        # Remove parentheses and normalize
        slug = category_name.lower()
        slug = slug.replace('(', '').replace(')', '')
        slug = slug.replace(' ', '-')
        slug = slug.strip('-')
        
        return slug

    def _load_category_registry(self, category_profile):
        """
        Load category brand registry data using the profile's brand_registry_slug.
        
        For hierarchical categories:
        - Subcategories use their parent category's brand registry
        - Categories and Industries use their own brand registry
        
        Args:
            category_profile: CategoryProfile instance with brand_registry_slug property
            
        Returns:
            dict: Category registry data or empty dict if not found
        """
        if not category_profile:
            return {}
        
        # Use the brand_registry_slug property which handles hierarchical lookup
        registry_slug = category_profile.brand_registry_slug
        if not registry_slug:
            return {}
        
        if registry_slug in self._category_cache:
            return self._category_cache[registry_slug]
        
        try:
            registry_data = load_category_data(registry_slug)
            self._category_cache[registry_slug] = registry_data
            logger.debug(f"Loaded brand registry for category profile {category_profile.name} using registry: {registry_slug}")
            return registry_data
        except (FileNotFoundError, json.JSONDecodeError) as e:
            logger.warning(f"No brand registry found for category profile {category_profile.name} (registry: {registry_slug}): {e}")
            self._category_cache[registry_slug] = {}
            return {}

    # =========================================================================
    # Layer 1: Deterministic extraction
    # =========================================================================

    def extract_deterministic(self, response_text, known_brands=None, category_profile=None):
        """
        Fast deterministic extraction: find all brands via regex + heuristics.

        1. Match known brands from brand registry (with aliases)
        2. Discover new brands via capitalized-sequence heuristic + stopword filtering
        3. Extract position, count, contexts, sentiment, role
        4. Parse recommendation order
        5. Extract citations

        Args:
            response_text: Plain text AI response about a product category.
            known_brands: List of known brand names to search for (legacy, will be supplemented by registry).
            category_profile: CategoryProfile instance for loading brand registry and stopwords.

        Returns:
            dict with keys:
                brand_data: {brand_name: {mention_count, first_position, ...}}
                recommendation_order: [brand_name, ...]
                citations: [citation_dict, ...]
                total_mentions: int
        """
        known_brands = known_brands or []

        if not response_text or not response_text.strip():
            return {
                'brand_data': {},
                'recommendation_order': [],
                'citations': [],
                'total_mentions': 0,
            }

        # Load category brand registry using the profile's brand_registry_slug
        registry_data = self._load_category_registry(category_profile)
        category_slug = category_profile.brand_registry_slug if category_profile else None
        registry_brands = registry_data.get('brands', {})
        
        # Combine legacy known_brands with registry brands
        all_known_brands = set(known_brands)
        all_known_brands.update(registry_brands.keys())
        
        # Also add all aliases to the search set
        brand_to_canonical = {}  # maps search terms to canonical brand names
        for canonical, brand_info in registry_brands.items():
            brand_to_canonical[canonical.lower()] = canonical
            aliases = brand_info.get('aliases', [])
            for alias in aliases:
                if isinstance(alias, str):
                    brand_to_canonical[alias.lower()] = canonical

        paragraphs = response_text.split('\n')
        sentences = re.split(r'(?<=[.!?])\s+', response_text)

        # ── Step 1: Match known brands (with registry aliases) ────────────
        brand_data = defaultdict(lambda: {
            'mention_count': 0,
            'first_position': None,
            'first_paragraph': None,
            'character_offset': 0,
            'contexts': [],
            'positions': [],
            'raw_name': '',
        })

        found_names = set()  # lowercase names already matched

        # Match all known brands and aliases
        for search_term, canonical in brand_to_canonical.items():
            search_name = search_term  # already lowercase from brand_to_canonical
            
            # Skip search terms that are common English words (causes massive false positives)
            COMMON_WORDS = {'to', 'a', 'an', 'the', 'is', 'it', 'in', 'on', 'or', 'as', 'at', 'by',
                           'we', 'be', 'do', 'go', 'so', 'no', 'up', 'if', 'my', 'me', 'he', 'of',
                           'ok', 'and', 'for', 'not', 'but', 'you', 'all', 'can', 'had', 'her', 'was',
                           'one', 'our', 'out', 'wow', 'way', 'new', 'now', 'old', 'see', 'use',
                           'how', 'its', 'let', 'say', 'she', 'too', 'has', 'get', 'got', 'him'}
            if search_name.lower() in COMMON_WORDS:
                continue
            
            # Create regex pattern for the search term
            pattern = re.compile(
                r'\b' + re.escape(search_name) + r'\b', re.IGNORECASE
            )
            matches = list(pattern.finditer(response_text))
            
            if not matches:
                # Apostrophe-aware fallback
                apos_pattern = make_apostrophe_aware_pattern(search_name)
                matches = list(apos_pattern.finditer(response_text))

            for match in matches:
                matched_text = match.group(0)
                # Use registry canonical name, not normalized matched text
                bd = brand_data[canonical]
                bd['mention_count'] += 1
                bd['positions'].append(match.start())
                if not bd['raw_name']:
                    bd['raw_name'] = matched_text
                if bd['first_position'] is None or match.start() < bd['first_position']:
                    bd['first_position'] = match.start()
                    bd['character_offset'] = match.start()
                    bd['raw_name'] = matched_text
                found_names.add(canonical.lower())
        
        # Also match any legacy known_brands not in registry
        for brand_name in all_known_brands:
            if not brand_name or not brand_name.strip():
                continue
            name_clean = brand_name.strip()
            
            # Skip if already matched via registry
            if name_clean.lower() in [canonical.lower() for canonical in brand_data.keys()]:
                continue

            # Try exact match first, then apostrophe-aware fallback
            pattern = re.compile(
                r'\b' + re.escape(name_clean) + r'\b', re.IGNORECASE
            )
            matches = list(pattern.finditer(response_text))
            if not matches:
                # Apostrophe-aware: "Paulas Choice" matches "Paula's Choice"
                apos_pattern = make_apostrophe_aware_pattern(name_clean)
                matches = list(apos_pattern.finditer(response_text))

            for match in matches:
                matched_text = match.group(0)
                canonical = self._normalize_brand_name(matched_text)
                bd = brand_data[canonical]
                bd['mention_count'] += 1
                bd['positions'].append(match.start())
                if not bd['raw_name']:
                    bd['raw_name'] = matched_text
                if bd['first_position'] is None or match.start() < bd['first_position']:
                    bd['first_position'] = match.start()
                    bd['character_offset'] = match.start()
                    bd['raw_name'] = matched_text
                found_names.add(canonical.lower())

        # ── Step 2: Discover new brands via heuristic + stopword filtering ─
        category_name = category_profile.name if category_profile else None
        discovered = self._discover_brand_names(response_text, found_names, category_name=category_name)
        
        # Filter discovered brands using registry stopwords
        if category_slug:
            discovered = filter_potential_brands(discovered, category_slug)
        
        for raw_name in discovered:
            # Use registry normalization if available
            if category_slug:
                canonical = normalize_brand_name(raw_name, category_slug)
            else:
                canonical = self._normalize_brand_name(raw_name)
                
            if canonical.lower() in {k.lower() for k in brand_data}:
                continue  # already captured via known brands
            pattern = re.compile(
                r'\b' + re.escape(raw_name) + r'\b', re.IGNORECASE
            )
            for match in pattern.finditer(response_text):
                bd = brand_data[canonical]
                bd['mention_count'] += 1
                bd['positions'].append(match.start())
                if not bd['raw_name']:
                    bd['raw_name'] = match.group(0)
                if bd['first_position'] is None or match.start() < bd['first_position']:
                    bd['first_position'] = match.start()
                    bd['character_offset'] = match.start()
                    bd['raw_name'] = match.group(0)

        # ── Step 3: Compute paragraph numbers and contexts ──────────────
        for canonical, bd in brand_data.items():
            if bd['first_position'] is None:
                continue

            # Paragraph number for first mention
            offset = 0
            for i, para in enumerate(paragraphs):
                if bd['first_position'] < offset + len(para) + 1:
                    bd['first_paragraph'] = i + 1
                    break
                offset += len(para) + 1
            if bd['first_paragraph'] is None:
                bd['first_paragraph'] = 1

            # Collect context sentences
            raw_name = bd['raw_name'] or canonical
            for sent in sentences:
                if re.search(
                    r'\b' + re.escape(raw_name) + r'\b', sent, re.IGNORECASE
                ):
                    ctx = sent.strip()
                    if ctx and ctx not in bd['contexts']:
                        bd['contexts'].append(ctx)

        # ── Step 4: Compute sentiment and roles ─────────────────────────
        for canonical, bd in brand_data.items():
            if bd['mention_count'] == 0:
                continue
            bd['sentiment'] = self._extract_sentiment(bd['contexts'])

        # ── Step 5: Parse recommendation order ──────────────────────────
        all_brand_names = [
            name for name, bd in brand_data.items() if bd['mention_count'] > 0
        ]
        recommendation_order = self._parse_recommendation_order(
            response_text, all_brand_names
        )

        # ── Step 6: Assign roles ────────────────────────────────────────
        rec_set = set(recommendation_order[:3])
        multiple_brands = len(all_brand_names) > 1

        for canonical, bd in brand_data.items():
            if bd['mention_count'] == 0:
                continue
            if bd.get('sentiment') == 'negative':
                bd['role'] = 'warned_against'
            elif canonical in rec_set:
                bd['role'] = 'recommended'
            elif multiple_brands:
                bd['role'] = 'compared'
            else:
                bd['role'] = 'listed'

        # ── Step 7: Feature attribution ─────────────────────────────────
        for canonical, bd in brand_data.items():
            features = []
            for pat_template in self.FEATURE_PATTERNS:
                escaped = re.escape(canonical)
                pat = pat_template.format(brand=escaped)
                for ctx in bd.get('contexts', []):
                    m = re.search(pat, ctx, re.IGNORECASE)
                    if m:
                        feat = m.group(1).strip()[:100]
                        if feat and feat not in features:
                            features.append(feat)
            bd['features'] = features

        # ── Step 8: Extract citations ───────────────────────────────────
        citations = self._extract_citations(response_text)

        # ── Totals ──────────────────────────────────────────────────────
        total_mentions = sum(
            bd['mention_count'] for bd in brand_data.values()
        )

        # Merge brand name variants (e.g., "CeraVe" and "Cerave")
        brand_data = self._merge_brand_variants(dict(brand_data))

        return {
            'brand_data': dict(brand_data),
            'recommendation_order': recommendation_order,
            'citations': citations,
            'total_mentions': total_mentions,
        }

    def _discover_brand_names(self, response_text, already_found, category_name=None):
        """
        Discover potential brand names not in the known list.

        Uses the smart markdown-aware brand filter from app.shared.brand_filter
        which strips headings, bold labels, and other formatting artifacts
        before applying capitalization heuristics.

        Non-brand words are loaded from JSON files (global + per-category).

        Args:
            response_text: The AI response text.
            already_found: Set of lowercase brand names already matched.
            category_name: Category name for category-specific filtering.

        Returns:
            List of discovered brand name strings.
        """
        non_brand_lower = get_non_brand_words(category_name)
        discovered = _smart_discover_brands(
            response_text=response_text,
            already_found=already_found,
            non_brand_lower=non_brand_lower,
            category_name=category_name,
        )

        logger.debug(
            "Brand discovery: found %d potential brand names (already_known=%d)",
            len(discovered), len(already_found),
        )
        return discovered

    def _extract_sentiment(self, contexts):
        """
        Compute sentiment from context sentences using word lists.

        Args:
            contexts: List of sentence strings containing a brand mention.

        Returns:
            str: 'positive', 'negative', 'neutral', or 'mixed'
        """
        if not contexts:
            return 'neutral'

        pos_count = 0
        neg_count = 0

        for ctx in contexts:
            ctx_lower = ctx.lower()
            pos_count += sum(
                1 for w in self.POSITIVE_WORDS
                if re.search(r'\b' + re.escape(w) + r'\b', ctx_lower)
            )
            neg_count += sum(
                1 for w in self.NEGATIVE_WORDS
                if re.search(r'\b' + re.escape(w) + r'\b', ctx_lower)
            )

        total = pos_count + neg_count
        if total == 0:
            return 'neutral'
        elif pos_count > 0 and neg_count > 0:
            return 'mixed'
        elif pos_count > neg_count:
            return 'positive'
        else:
            return 'negative'

    def _parse_recommendation_order(self, text, brand_names):
        """
        Parse numbered lists, headings, and superlatives for brand ordering.

        Looks for:
          1. Numbered list items: "1. BrandName", "1) BrandName"
          2. Superlatives / recommendation phrases: "best overall: BrandName"
          3. Heading order: "### BrandName"

        Args:
            text: Full response text.
            brand_names: List of brand name strings to search for.

        Returns:
            List of brand names in recommendation order (first = most recommended).
        """
        order = []

        if not brand_names or not text:
            return order

        # 1. Numbered list: "1. BrandName" or "1) BrandName"
        numbered = re.findall(
            r'(?:^|\n)\s*\d+[\.\)]\s*\*{0,2}([^\n*]+)', text
        )
        for item in numbered:
            for bn in brand_names:
                if bn.lower() in item.lower() and bn not in order:
                    order.append(bn)

        # 2. Superlatives / recommendation phrases
        rec_phrases = [
            r'(?:best overall|top pick|first choice|most recommended|'
            r'our pick|number one|#1)[:\s]*([^\n.]+)',
            r'(?:we recommend|i recommend|recommended)[:\s]*([^\n.]+)',
            r'(?:winner|top choice|best option)[:\s]*([^\n.]+)',
        ]
        top_pick_found = False
        for pat in rec_phrases:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                fragment = m.group(1)
                for bn in brand_names:
                    if bn.lower() in fragment.lower() and bn not in order:
                        if not top_pick_found:
                            order.insert(0, bn)
                            top_pick_found = True
                        else:
                            order.append(bn)

        # 3. Heading order as fallback
        headings = re.findall(r'(?:^|\n)#{1,3}\s+(.+)', text)
        for heading in headings:
            for bn in brand_names:
                if bn.lower() in heading.lower() and bn not in order:
                    order.append(bn)

        return order

    def _extract_citations(self, response_text):
        """
        Extract URLs, domains, source references, and academic citations.

        Based on ResponseIntelligenceService.extract_citations but simplified
        for category-level use (no brand_domain_map needed).

        Args:
            response_text: The AI response text.

        Returns:
            List of citation dicts with url, domain, anchor_text,
            context_sentence, citation_type, position_in_response.
        """
        if not response_text:
            return []

        citations = []
        sentences = re.split(r'(?<=[.!?])\s+', response_text)
        seen = set()

        def _get_sentence_for_pos(pos):
            offset = 0
            for s in sentences:
                if offset <= pos < offset + len(s) + 1:
                    return s.strip()
                offset += len(s) + 1
            return ''

        # 1. Markdown links [text](url)
        for m in re.finditer(
            r'\[([^\]]+)\]\((https?://[^\s\)]+)\)', response_text
        ):
            anchor, url = m.group(1), m.group(2)
            domain = urlparse(url).netloc.lower()
            key = ('url', url, m.start())
            if key not in seen:
                seen.add(key)
                citations.append({
                    'url': url,
                    'domain': domain,
                    'anchor_text': anchor,
                    'context_sentence': _get_sentence_for_pos(m.start()),
                    'citation_type': 'direct_link',
                    'position_in_response': m.start(),
                })

        # 2. Full URLs (not already captured by markdown)
        for m in re.finditer(r'https?://[^\s\)\]<>"]+', response_text):
            url = m.group(0).rstrip('.,;:')
            if ('url', url, m.start()) in seen:
                continue
            domain = urlparse(url).netloc.lower()
            seen.add(('url', url, m.start()))
            citations.append({
                'url': url,
                'domain': domain,
                'anchor_text': url[:500],
                'context_sentence': _get_sentence_for_pos(m.start()),
                'citation_type': 'direct_link',
                'position_in_response': m.start(),
            })

        # 3. Bare domains (e.g., "philips.com")
        for m in re.finditer(
            r'\b([a-zA-Z0-9-]+\.(?:com|org|net|edu|gov|io|co|uk|de|fr|in))\b',
            response_text,
        ):
            domain = m.group(1).lower()
            key = ('domain', domain, m.start())
            if key in seen:
                continue
            seen.add(key)
            citations.append({
                'url': f'https://{domain}',
                'domain': domain,
                'anchor_text': domain,
                'context_sentence': _get_sentence_for_pos(m.start()),
                'citation_type': 'reference',
                'position_in_response': m.start(),
            })

        # 4. Known source mentions ("according to WHO", "FDA-approved")
        for source_name in self.KNOWN_SOURCES:
            for m in re.finditer(
                r'\b' + re.escape(source_name) + r'\b',
                response_text,
                re.IGNORECASE,
            ):
                key = ('source', source_name.lower(), m.start())
                if key in seen:
                    continue
                seen.add(key)
                citations.append({
                    'url': '',
                    'domain': source_name.lower().replace(' ', ''),
                    'anchor_text': source_name,
                    'context_sentence': _get_sentence_for_pos(m.start()),
                    'citation_type': 'source_mention',
                    'position_in_response': m.start(),
                })

        # 5. Academic / study citations
        for pat in self.STUDY_PATTERNS:
            for m in re.finditer(pat, response_text, re.IGNORECASE):
                key = ('study', m.group(0).lower().strip()[:80], m.start())
                if key in seen:
                    continue
                seen.add(key)
                citations.append({
                    'url': '',
                    'domain': '',
                    'anchor_text': m.group(0).strip()[:500],
                    'context_sentence': _get_sentence_for_pos(m.start()),
                    'citation_type': 'study_citation',
                    'position_in_response': m.start(),
                })

        citations.sort(key=lambda c: c['position_in_response'])
        return citations

    # =========================================================================
    # Layer 2: LLM structured extraction
    # =========================================================================

    def extract_structured(self, response_text, category_name):
        """
        LLM-based extraction: get adjectives, features, problems, trust signals.

        Uses gpt-4o-mini with JSON structured output. Cost: ~$0.0003 per call.

        Args:
            response_text: The AI response text about a category.
            category_name: Name of the category (for the system prompt).

        Returns:
            List of dicts, each with:
                brand_name, adjectives, features, problems_addressed, trust_signals
            Returns empty list if LLM call fails.
        """
        if not response_text or not response_text.strip():
            return []

        system_prompt = self._LLM_SYSTEM_PROMPT.format(
            category_name=category_name
        )
        user_prompt = (
            f"Extract all brand mentions and their attributes from this AI "
            f"response about {category_name}:\n\n{response_text}"
        )

        try:
            response = self.client.chat.completions.create(
                model='gpt-4o-mini',
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                max_tokens=2000,
                temperature=0.1,
            )
            raw_content = response.choices[0].message.content or ''
            return self._parse_llm_extraction(raw_content)
        except Exception as e:
            logger.warning(
                "LLM structured extraction failed: %s. "
                "Falling back to deterministic-only results.",
                e,
            )
            return []

    def _parse_llm_extraction(self, raw_content):
        """
        Parse the LLM's JSON response into a list of brand attribute dicts.

        Handles common LLM response quirks: markdown code fences, trailing
        commas, nested objects.

        Args:
            raw_content: Raw string from LLM response.

        Returns:
            List of dicts with brand_name, adjectives, features,
            problems_addressed, trust_signals.
        """
        cleaned = raw_content.strip()

        # Strip markdown code fences
        if cleaned.startswith('```'):
            cleaned = re.sub(r'^```\w*\s*', '', cleaned)
            cleaned = re.sub(r'\s*```$', '', cleaned)

        # Remove trailing commas (common LLM JSON error)
        cleaned = re.sub(r',\s*]', ']', cleaned)
        cleaned = re.sub(r',\s*}', '}', cleaned)

        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError:
            # Try to find a JSON object or array
            brace_start = cleaned.find('{')
            brace_end = cleaned.rfind('}')
            if brace_start != -1 and brace_end != -1:
                try:
                    parsed = json.loads(cleaned[brace_start:brace_end + 1])
                except json.JSONDecodeError:
                    logger.warning(
                        "Failed to parse LLM extraction JSON. "
                        "Content (first 500 chars): %s",
                        cleaned[:500],
                    )
                    return []
            else:
                logger.warning("No JSON found in LLM extraction response.")
                return []

        # Extract the brands list
        if isinstance(parsed, dict):
            brands_list = parsed.get('brands', [])
        elif isinstance(parsed, list):
            brands_list = parsed
        else:
            logger.warning(
                "Unexpected LLM extraction format: %s", type(parsed)
            )
            return []

        results = []
        valid_sentiments = {'positive', 'negative', 'neutral', 'mixed'}
        valid_roles = {'recommended', 'compared', 'warned_against', 'listed'}

        for item in brands_list:
            if not isinstance(item, dict):
                continue
            brand_name = item.get('brand_name', '').strip()
            if not brand_name:
                continue

            # Parse sentiment (validate against allowed values)
            raw_sentiment = str(item.get('sentiment', '')).lower().strip()
            sentiment = raw_sentiment if raw_sentiment in valid_sentiments else None

            # Parse role (validate against allowed values)
            raw_role = str(item.get('role', '')).lower().strip()
            role = raw_role if raw_role in valid_roles else None

            result = {
                'brand_name': self._normalize_brand_name(brand_name),
                'adjectives': self._ensure_string_list(
                    item.get('adjectives', [])
                ),
                'features': self._ensure_string_list(
                    item.get('features', [])
                ),
                'problems_addressed': self._ensure_string_list(
                    item.get('problems_addressed', [])
                ),
                'trust_signals': self._ensure_string_list(
                    item.get('trust_signals', [])
                ),
            }
            if sentiment:
                result['sentiment'] = sentiment
            if role:
                result['role'] = role

            results.append(result)

        logger.debug(
            "LLM extraction parsed: %d brands extracted.", len(results)
        )
        return results

    @staticmethod
    def _ensure_string_list(value):
        """Ensure a value is a list of non-empty strings."""
        if not isinstance(value, list):
            if isinstance(value, str) and value.strip():
                return [value.strip()]
            return []
        return [
            str(item).strip() for item in value
            if item and str(item).strip()
        ]

    # =========================================================================
    # Combined pipeline
    # =========================================================================

    def extract_from_execution(self, execution, category_profile, use_llm=True):
        """
        Full extraction pipeline for a single CategoryScanExecution with DiscoveredBrand support.

        1. Run Layer 1 deterministic extraction
        2. Optionally run Layer 2 LLM extraction
        3. Merge results (LLM fills in adjectives/features/problems/trust_signals)
        4. Separate known brands from unknown candidates
        5. Create CategoryBrandMention records for KNOWN brands only
        6. Process unknown candidates through quality filters and upsert to DiscoveredBrand
        7. Mark execution.extraction_completed = True

        Args:
            execution: CategoryScanExecution instance with response_text.
            category_profile: CategoryProfile instance (for known_brands).
            use_llm: Whether to run Layer 2 LLM extraction (default True).

        Returns:
            List of created CategoryBrandMention objects (known brands only).
        """
        from app.category.models import CategoryBrandMention

        response_text = execution.response_text or ''
        if not response_text.strip():
            logger.debug(
                "Skipping extraction for execution %s: empty response_text.",
                execution.id,
            )
            execution.extraction_completed = True
            execution.save(update_fields=['extraction_completed', 'updated_at'])
            return []

        known_brands = category_profile.known_brands or []
        category_slug = getattr(category_profile, 'brand_registry_slug', None) or self._get_category_slug(category_profile.name)

        # ── Layer 1: Deterministic extraction ───────────────────────────
        logger.debug(
            "Layer 1 (deterministic) for execution %s", execution.id
        )
        deterministic_result = self.extract_deterministic(
            response_text, known_brands=known_brands,
            category_profile=category_profile,
        )
        brand_data = deterministic_result['brand_data']
        recommendation_order = deterministic_result['recommendation_order']

        # ── Layer 2: LLM structured extraction (optional) ──────────────
        llm_brands = {}
        if use_llm and response_text.strip():
            logger.debug(
                "Layer 2 (LLM) for execution %s", execution.id
            )
            llm_results = self.extract_structured(
                response_text, category_profile.name
            )
            for lb in llm_results:
                key = lb['brand_name'].lower()
                llm_brands[key] = lb

        # ── Merge Layer 1 + Layer 2 ────────────────────────────────────
        # LLM may discover brands that Layer 1 missed. Add them.
        for key, lb in llm_brands.items():
            found = False
            for canonical in brand_data:
                if canonical.lower() == key:
                    found = True
                    break
            if not found:
                # Brand discovered by LLM but not by regex
                canonical = lb['brand_name']
                # Verify it actually appears in the text before adding
                pattern = re.compile(
                    r'\b' + re.escape(canonical) + r'\b', re.IGNORECASE
                )
                matches = list(pattern.finditer(response_text))
                if matches:
                    paragraphs = response_text.split('\n')
                    sentences = re.split(r'(?<=[.!?])\s+', response_text)
                    bd = {
                        'mention_count': len(matches),
                        'first_position': matches[0].start(),
                        'character_offset': matches[0].start(),
                        'raw_name': matches[0].group(0),
                        'positions': [m.start() for m in matches],
                        'contexts': [],
                        'first_paragraph': 1,
                        'features': [],
                        'sentiment': 'neutral',
                        'role': 'listed',
                    }
                    # Compute paragraph number
                    offset = 0
                    for i, para in enumerate(paragraphs):
                        if bd['first_position'] < offset + len(para) + 1:
                            bd['first_paragraph'] = i + 1
                            break
                        offset += len(para) + 1
                    # Collect contexts
                    for sent in sentences:
                        if re.search(
                            r'\b' + re.escape(canonical) + r'\b',
                            sent, re.IGNORECASE,
                        ):
                            ctx = sent.strip()
                            if ctx and ctx not in bd['contexts']:
                                bd['contexts'].append(ctx)
                    bd['sentiment'] = self._extract_sentiment(bd['contexts'])

                    # Assign role
                    rec_set = set(recommendation_order[:3])
                    if bd['sentiment'] == 'negative':
                        bd['role'] = 'warned_against'
                    elif canonical in rec_set:
                        bd['role'] = 'recommended'
                    elif len(brand_data) > 0:
                        bd['role'] = 'compared'
                    else:
                        bd['role'] = 'listed'

                    brand_data[canonical] = bd
                    logger.debug(
                        "LLM-discovered brand '%s' verified in text "
                        "(%d mentions).",
                        canonical, len(matches),
                    )

        # Merge LLM attributes into deterministic brand data
        for canonical, bd in brand_data.items():
            key = canonical.lower()
            if key in llm_brands:
                lb = llm_brands[key]
                bd['adjectives'] = lb.get('adjectives', [])
                # Merge features: deterministic features + LLM features
                det_features = bd.get('features', [])
                llm_features = lb.get('features', [])
                merged_features = list(det_features)
                for f in llm_features:
                    if f not in merged_features:
                        merged_features.append(f)
                bd['features'] = merged_features
                bd['problems_addressed'] = lb.get('problems_addressed', [])
                bd['trust_signals'] = lb.get('trust_signals', [])

                # LLM sentiment overrides word-list sentiment (handles
                # negation, context, hedging — far more accurate)
                llm_sentiment = lb.get('sentiment')
                if llm_sentiment in ('positive', 'negative', 'neutral', 'mixed'):
                    bd['sentiment'] = llm_sentiment

                # LLM role overrides heuristic role (understands context
                # like "I'd recommend X" vs "X is also worth considering")
                llm_role = lb.get('role')
                if llm_role in ('recommended', 'compared', 'warned_against', 'listed'):
                    bd['role'] = llm_role
            else:
                # No LLM data for this brand — keep word-list sentiment as fallback
                bd.setdefault('adjectives', [])
                bd.setdefault('features', bd.get('features', []))
                bd.setdefault('problems_addressed', [])
                bd.setdefault('trust_signals', [])

        # ── NEW: Separate known brands from unknown candidates ─────────
        known_brand_data = {}
        unknown_candidates = {}

        for canonical, bd in brand_data.items():
            if bd.get('mention_count', 0) == 0:
                continue
                
            # Check if this brand is known in the registry
            is_known, registry_canonical = is_known_brand(canonical, category_slug) if category_slug else (False, "")
            
            if is_known:
                # Use the registry canonical name
                known_brand_data[registry_canonical] = bd
                logger.debug(f"Known brand: '{canonical}' -> '{registry_canonical}'")
            else:
                # Apply quality filters for unknown candidates
                if self._passes_quality_filters(canonical, category_slug):
                    unknown_candidates[canonical] = bd
                    logger.debug(f"Unknown brand candidate: '{canonical}'")
                else:
                    logger.debug(f"Filtered out low-quality candidate: '{canonical}'")

        # ── Create CategoryBrandMention records for KNOWN brands only ───
        mentions_created = []
        # Sort known brands by first position for mention_position assignment
        sorted_known_brands = sorted(
            known_brand_data.items(),
            key=lambda x: x[1].get('first_position') or 0,
        )

        for position, (canonical, bd) in enumerate(sorted_known_brands, start=1):
            # Pick the best context sentence (first one)
            context_sentence = bd['contexts'][0] if bd.get('contexts') else ''

            try:
                mention = CategoryBrandMention.objects.create(
                    execution=execution,
                    scan=execution.scan,
                    brand_name=canonical,
                    raw_name=bd.get('raw_name', canonical),
                    mention_position=position,
                    character_offset=bd.get('character_offset', 0),
                    paragraph_number=bd.get('first_paragraph', 1),
                    context_sentence=context_sentence[:5000],
                    sentiment=bd.get('sentiment', 'neutral'),
                    role=bd.get('role', 'listed'),
                    adjectives=bd.get('adjectives', []),
                    features=bd.get('features', []),
                    problems_addressed=bd.get('problems_addressed', []),
                    trust_signals=bd.get('trust_signals', []),
                )
                mentions_created.append(mention)
            except Exception as e:
                logger.error(
                    "Failed to create CategoryBrandMention for '%s' in "
                    "execution %s: %s",
                    canonical, execution.id, e,
                )

        # ── Process unknown candidates into DiscoveredBrand ─────────────
        discovered_count = 0
        for canonical, bd in unknown_candidates.items():
            context_sentence = bd['contexts'][0] if bd.get('contexts') else ''
            discovered = self._upsert_discovered_brand(
                category_profile, canonical, context_sentence, execution.scan
            )
            if discovered:
                discovered_count += 1

        # Mark execution as extracted
        execution.extraction_completed = True
        execution.save(update_fields=['extraction_completed', 'updated_at'])

        logger.info(
            "Extraction complete for execution %s: %d known brands (mentions), "
            "%d unknown candidates (discovered), LLM=%s",
            execution.id,
            len(mentions_created),
            discovered_count,
            'yes' if use_llm and llm_brands else 'no',
        )

        return mentions_created

    def extract_from_scan(self, scan, use_llm=True, max_workers=10):
        """
        Process all completed executions in a scan.

        Uses ThreadPoolExecutor for parallelism. Each execution is processed
        independently — the OpenAI client is thread-safe and DB writes happen
        per-execution.

        1. Get all completed executions where extraction_completed=False
        2. Run extract_from_execution for each (parallel)
        3. Update scan.brands_discovered and scan.total_mentions
        4. Return total mentions created

        Args:
            scan: CategoryScan instance.
            use_llm: Whether to use LLM extraction (default True).
            max_workers: Max threads for parallel processing (default 10).

        Returns:
            Total number of CategoryBrandMention records created.
        """
        from app.category.models import CategoryBrandMention

        category_profile = scan.category

        executions = scan.executions.filter(
            status='completed',
            extraction_completed=False,
        )
        execution_list = list(executions)
        total_executions = len(execution_list)

        if total_executions == 0:
            logger.info(
                "No unprocessed executions for scan %s. Nothing to extract.",
                scan.id,
            )
            return 0

        logger.info(
            "Starting extraction for scan %s: %d executions, "
            "use_llm=%s, max_workers=%d",
            scan.id, total_executions, use_llm, max_workers,
        )

        # Update scan status
        scan.mark_status('extracting')

        all_mentions = []
        errors = 0

        # Use ThreadPoolExecutor for parallel extraction
        effective_workers = min(max_workers, total_executions)

        if effective_workers <= 1:
            # Single-threaded fallback
            for i, execution in enumerate(execution_list, 1):
                try:
                    mentions = self.extract_from_execution(
                        execution, category_profile, use_llm=use_llm
                    )
                    all_mentions.extend(mentions)
                except Exception as e:
                    logger.error(
                        "Extraction failed for execution %s: %s",
                        execution.id, e,
                    )
                    errors += 1
                if i % 25 == 0 or i == total_executions:
                    logger.info(
                        "  [%d/%d] executions processed (mentions so far: %d)",
                        i, total_executions, len(all_mentions),
                    )
        else:
            with ThreadPoolExecutor(max_workers=effective_workers) as executor:
                future_to_exec = {
                    executor.submit(
                        self.extract_from_execution,
                        execution,
                        category_profile,
                        use_llm,
                    ): execution
                    for execution in execution_list
                }

                completed = 0
                for future in as_completed(future_to_exec):
                    execution = future_to_exec[future]
                    completed += 1
                    try:
                        mentions = future.result()
                        all_mentions.extend(mentions)
                    except Exception as e:
                        logger.error(
                            "Extraction failed for execution %s: %s",
                            execution.id, e,
                        )
                        errors += 1

                    if completed % 25 == 0 or completed == total_executions:
                        logger.info(
                            "  [%d/%d] executions processed "
                            "(mentions so far: %d, errors: %d)",
                            completed, total_executions,
                            len(all_mentions), errors,
                        )

        # ── Update scan summary ─────────────────────────────────────────
        unique_brands = set()
        total_mention_count = 0
        for mention in all_mentions:
            unique_brands.add(mention.brand_name)
            # Each CategoryBrandMention record = 1 brand per execution
            # Count actual mentions from the brand_data we extracted
            total_mention_count += 1

        # Also count from DB for accuracy
        db_total = CategoryBrandMention.objects.filter(scan=scan).count()
        db_brands = (
            CategoryBrandMention.objects
            .filter(scan=scan)
            .values_list('brand_name', flat=True)
            .distinct()
            .count()
        )

        scan.brands_discovered = db_brands
        scan.total_mentions = db_total
        scan.save(update_fields=[
            'brands_discovered', 'total_mentions', 'updated_at'
        ])

        logger.info(
            "Extraction complete for scan %s: %d brands discovered, "
            "%d mention records created, %d errors across %d executions.",
            scan.id, db_brands, db_total, errors, total_executions,
        )

        return db_total

    # =========================================================================
    # Brand name normalization
    # =========================================================================

    @staticmethod
    def _normalize_brand_name(raw_name):
        """
        Normalize brand name: strip whitespace, apply title case for
        all-lower or all-upper names, preserve mixed case.

        Examples:
            "neutrogena"  -> "Neutrogena"
            "OLAY"        -> "Olay"
            "CeraVe"      -> "CeraVe"  (mixed case preserved)
            "  la roche-posay " -> "La Roche-Posay"
            "the ordinary" -> "The Ordinary"

        Args:
            raw_name: The raw brand name string.

        Returns:
            Normalized brand name string.
        """
        name = raw_name.strip()
        if not name:
            return name

        # If all lowercase or all uppercase, apply title case
        if name.islower() or name.isupper():
            # Title case, but preserve hyphen separators
            parts = name.split('-')
            titled = '-'.join(p.capitalize() for p in parts)
            # Handle multi-word
            words = titled.split()
            return ' '.join(
                w.capitalize() if w.islower() else w for w in words
            )

        # Mixed case — preserve original (e.g., "CeraVe", "LaRoche-Posay")
        return name

    @staticmethod
    def _merge_brand_variants(brand_data):
        """
        Merge brand name variants that refer to the same entity.

        Uses case-insensitive comparison. Keeps the first-seen form
        as canonical, merges mention counts, positions, and contexts.

        Args:
            brand_data: dict of {brand_name: brand_data_dict}

        Returns:
            Merged dict with deduplicated brand names.
        """
        merged = {}
        canonical_map = {}  # lowercase -> canonical_name

        for brand_name, data in brand_data.items():
            key = brand_name.lower()
            if key in canonical_map:
                # Merge into existing canonical entry
                canonical = canonical_map[key]
                existing = merged[canonical]
                existing['mention_count'] += data.get('mention_count', 0)
                existing['positions'].extend(data.get('positions', []))

                # Update first_position if this variant appeared earlier
                new_first = data.get('first_position')
                if new_first is not None:
                    if existing['first_position'] is None or \
                       new_first < existing['first_position']:
                        existing['first_position'] = new_first
                        existing['character_offset'] = new_first
                        existing['first_paragraph'] = data.get(
                            'first_paragraph',
                            existing['first_paragraph'],
                        )
                        existing['raw_name'] = data.get(
                            'raw_name', existing['raw_name']
                        )

                # Merge contexts (deduplicated)
                for ctx in data.get('contexts', []):
                    if ctx not in existing['contexts']:
                        existing['contexts'].append(ctx)
            else:
                # New brand — register as canonical
                canonical_map[key] = brand_name
                merged[brand_name] = data

        return merged

    # =========================================================================
    # DiscoveredBrand quality filters and management
    # =========================================================================

    def _passes_quality_filters(self, brand_candidate, category_slug=None):
        """
        Apply quality filters to unknown brand candidates.
        
        Rejects candidates that are:
        - Less than 2 words AND not title case (single lowercase words are noise)
        - Contains newlines or special characters  
        - Is a substring of a product type from the registry
        - Longer than 50 characters (probably a product name, not a brand)
        - Matches common sentence starters/filler words
        
        Args:
            brand_candidate: Raw brand name candidate string
            category_slug: Category slug for product type filtering
            
        Returns:
            bool: True if candidate passes quality filters
        """
        if not brand_candidate or not brand_candidate.strip():
            return False
        
        candidate = brand_candidate.strip()
        
        # Reject if contains newlines or problematic characters
        if '\n' in candidate or '\r' in candidate:
            return False
        
        # Reject if contains excessive special characters (but allow hyphens, apostrophes)
        special_chars = set(candidate) - set('abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789 \'-&.')
        if special_chars:
            return False
        
        # Reject if too long (likely a product description, not a brand)
        if len(candidate) > 50:
            return False
        
        # Single word quality check - must be title case
        words = candidate.split()
        if len(words) == 1:
            word = words[0]
            # Single lowercase words are usually noise
            if word.islower():
                return False
            # Reject common sentence starters
            if word.lower() in {'the', 'this', 'that', 'these', 'those', 'some', 'many', 'few', 'all'}:
                return False
        
        # Check against product types if we have category data
        if category_slug:
            try:
                registry_data = load_category_data(category_slug)
                product_types = registry_data.get('product_types', [])
                candidate_lower = candidate.lower()
                
                # Reject if it's a substring of any product type
                for product_type in product_types:
                    if isinstance(product_type, str):
                        if candidate_lower in product_type.lower() or product_type.lower() in candidate_lower:
                            return False
            except (FileNotFoundError, json.JSONDecodeError):
                pass
        
        return True

    def _upsert_discovered_brand(self, category, brand_name, context_sentence, scan):
        """
        Create or update a DiscoveredBrand entry.
        
        Logic:
        - If exists: increment mention_count, update prompt_count, append context if < 3 samples
        - If new: create with mention_count=1 
        - Cap at 200 pending per category (delete lowest mention_count if exceeded)
        
        Args:
            category: CategoryProfile instance
            brand_name: Normalized brand name
            context_sentence: Sample context sentence
            scan: CategoryScan instance (to track responses)
        
        Returns:
            DiscoveredBrand instance or None if filtered out
        """
        from app.category.models import DiscoveredBrand
        from django.db import transaction
        
        try:
            with transaction.atomic():
                discovered, created = DiscoveredBrand.objects.get_or_create(
                    category=category,
                    brand_name=brand_name,
                    defaults={
                        'mention_count': 1,
                        'prompt_count': 1,
                        'sample_contexts': [context_sentence[:500]] if context_sentence else [],
                    }
                )
                
                if not created:
                    # Update existing entry
                    discovered.mention_count += 1
                    # Track unique responses via scan - simplified approach
                    discovered.prompt_count = discovered.mention_count  # For now, approximate
                    
                    # Add context if we have fewer than 3 samples
                    if context_sentence and len(discovered.sample_contexts) < 3:
                        context_short = context_sentence[:500]
                        if context_short not in discovered.sample_contexts:
                            discovered.sample_contexts.append(context_short)
                    
                    discovered.save(update_fields=['mention_count', 'prompt_count', 'sample_contexts', 'last_seen'])
                
                # Cleanup: cap at 200 pending per category
                pending_count = DiscoveredBrand.objects.filter(
                    category=category, status='pending'
                ).count()
                
                if pending_count > 200:
                    # Delete the one with lowest mention_count
                    to_delete = DiscoveredBrand.objects.filter(
                        category=category, status='pending'
                    ).order_by('mention_count', 'first_seen').first()
                    
                    if to_delete:
                        logger.debug(f"Deleting low-count discovered brand: {to_delete.brand_name} ({to_delete.mention_count} mentions)")
                        to_delete.delete()
                
                return discovered
                
        except Exception as e:
            logger.error(f"Error upserting discovered brand '{brand_name}': {e}")
            return None
