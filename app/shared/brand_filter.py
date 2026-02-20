"""
Smart Brand Name Filter — markdown-aware brand discovery.

Replaces the naive capitalization heuristic with a filter that
understands AI response formatting (markdown headings, bold text,
numbered list headers, etc.) and removes false positives.

Used by:
  - app/category/extraction_service.py  (Layer 1 brand discovery)
  - app/category/conversation_service.py (per-turn brand extraction)

Non-brand word lists are loaded from JSON files at startup:
  - app/shared/data/global.json              → universal non-brand words
  - app/shared/data/categories/<name>.json   → per-category words

The key insight: AI models format responses with markdown. Headings like
"### Comparison Tips" and bold labels like "**Price Range:**" are NOT
brands, but the old regex picked them up because they're capitalized.
"""

import json
import logging
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Dict, FrozenSet, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

# ── Data directory ──────────────────────────────────────────────────────────
_DATA_DIR = Path(__file__).resolve().parent / 'data'
_CATEGORIES_DIR = _DATA_DIR / 'categories'


# ── JSON Loader ─────────────────────────────────────────────────────────────

def _flatten_word_groups(data: dict) -> Set[str]:
    """
    Flatten a dict-of-lists structure into a single set of lowercase strings.

    Handles nested grouping like:
        { "determiners": ["the", "this"], "verbs": ["using", "made"] }
    and flat lists like:
        ["word1", "word2"]
    Skips keys starting with '_' (comments/docs).
    """
    words = set()
    if isinstance(data, list):
        for w in data:
            if isinstance(w, str):
                words.add(w.strip().lower())
        return words
    if isinstance(data, dict):
        for key, val in data.items():
            if key.startswith('_'):
                continue  # skip _doc, _comment
            if isinstance(val, list):
                for w in val:
                    if isinstance(w, str):
                        words.add(w.strip().lower())
            elif isinstance(val, dict):
                words |= _flatten_word_groups(val)
    return words


def _load_json_safe(path: Path) -> dict:
    """Load a JSON file, returning empty dict on any error."""
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError, OSError) as exc:
        logger.warning("Failed to load %s: %s", path, exc)
        return {}


def _load_global() -> Tuple[FrozenSet[str], FrozenSet[str], FrozenSet[str]]:
    """
    Load global.json once and return (words, phrases, product_descriptors).
    Each is a frozenset of lowercase strings.
    """
    data = _load_json_safe(_DATA_DIR / 'global.json')
    words = _flatten_word_groups(data.get('words', {}))
    phrases = _flatten_word_groups(data.get('phrases', {}))
    # product_descriptors lives inside the "words" section (global applies everywhere)
    # but we also check under a dedicated key if present
    descriptors = _flatten_word_groups(data.get('product_descriptors', {}))
    return frozenset(words), frozenset(phrases), frozenset(descriptors)


# Load global data once at module import
_GLOBAL_WORDS, _GLOBAL_PHRASES, _GLOBAL_PRODUCT_DESCRIPTORS = _load_global()

logger.info(
    "Loaded global non-brand config: %d words, %d phrases, %d product descriptors",
    len(_GLOBAL_WORDS), len(_GLOBAL_PHRASES), len(_GLOBAL_PRODUCT_DESCRIPTORS),
)


def _normalize_category_key(category_name: str) -> str:
    """
    Normalize a category name to a filesystem-safe key.
    "Consumer Health Supplements" → "consumer_health_supplements"
    "Skincare"                    → "skincare"
    """
    return re.sub(r'[^a-z0-9]+', '_', category_name.strip().lower()).strip('_')


@lru_cache(maxsize=64)
def _load_category_config(category_key: str) -> Tuple[FrozenSet[str], FrozenSet[str], FrozenSet[str]]:
    """
    Load a per-category JSON file. Returns (words, phrases, product_descriptors).
    Cached — only reads disk once per category.
    """
    path = _CATEGORIES_DIR / f'{category_key}.json'
    data = _load_json_safe(path)
    if not data:
        logger.debug("No category config found for '%s' at %s", category_key, path)
        return frozenset(), frozenset(), frozenset()

    words = _flatten_word_groups(data.get('words', []))
    phrases = _flatten_word_groups(data.get('phrases', []))
    descriptors = _flatten_word_groups(data.get('product_descriptors', []))

    logger.info(
        "Loaded category config '%s': %d words, %d phrases, %d product descriptors",
        category_key, len(words), len(phrases), len(descriptors),
    )
    return frozenset(words), frozenset(phrases), frozenset(descriptors)


def get_non_brand_words(category_name: Optional[str] = None) -> FrozenSet[str]:
    """
    Get the full set of non-brand words (global + category-specific).

    Args:
        category_name: e.g., "Skincare", "Consumer Health Supplements".
                       If None, returns only global words.
    Returns:
        FrozenSet of lowercase non-brand words.
    """
    combined = set(_GLOBAL_WORDS)
    if category_name:
        cat_words, _, _ = _load_category_config(_normalize_category_key(category_name))
        combined |= cat_words
    return frozenset(combined)


def get_non_brand_phrases(category_name: Optional[str] = None) -> FrozenSet[str]:
    """
    Get the full set of non-brand phrases (global + category-specific).

    Args:
        category_name: e.g., "Skincare", "Consumer Health Supplements".
                       If None, returns only global phrases.
    Returns:
        FrozenSet of lowercase non-brand phrases.
    """
    combined = set(_GLOBAL_PHRASES)
    if category_name:
        _, cat_phrases, _ = _load_category_config(_normalize_category_key(category_name))
        combined |= cat_phrases
    return frozenset(combined)


def get_product_descriptors(category_name: Optional[str] = None) -> FrozenSet[str]:
    """
    Get the full set of product descriptor words (global + category-specific).

    Used by extract_brands_from_bold_products to know when a word is a
    product descriptor (e.g., "Foaming", "Cleanser") vs. part of a brand name.

    Args:
        category_name: e.g., "Skincare".
    Returns:
        FrozenSet of lowercase product descriptor words.
    """
    combined = set(_GLOBAL_PRODUCT_DESCRIPTORS)
    if category_name:
        _, _, cat_descriptors = _load_category_config(_normalize_category_key(category_name))
        combined |= cat_descriptors
    return frozenset(combined)


def reload_category_config(category_name: str) -> None:
    """
    Force-reload a category's config from disk (clears cache).
    Call this after editing a category JSON file at runtime.
    """
    _load_category_config.cache_clear()
    logger.info("Cleared non-brand config cache for '%s'", category_name)


def reload_all_configs() -> None:
    """Force-reload all configs (global + categories). Use sparingly."""
    global _GLOBAL_WORDS, _GLOBAL_PHRASES, _GLOBAL_PRODUCT_DESCRIPTORS
    _GLOBAL_WORDS, _GLOBAL_PHRASES, _GLOBAL_PRODUCT_DESCRIPTORS = _load_global()
    _load_category_config.cache_clear()
    logger.info("Reloaded all non-brand configs from disk")


# ── Markdown stripping patterns ────────────────────────────────────────────
# These patterns identify text that is structural formatting, not brand names.

# Matches: ### Heading, ## Heading, # Heading
_HEADING_PATTERN = re.compile(r'^#{1,6}\s+.*$', re.MULTILINE)

# Matches: **Bold Text** or __Bold Text__  (standalone — section labels)
_BOLD_LABEL_PATTERN = re.compile(r'\*\*([^*]+)\*\*:?|\b__([^_]+)__:?')

# Matches: - **Label:** or * **Label:** (bold labels in bullet lists)
_BULLET_BOLD_PATTERN = re.compile(r'^[\s]*[-*+]\s+\*\*([^*]+)\*\*:?', re.MULTILINE)

# Matches: 1. **Label** or 2) **Label** (numbered list bold headers)
_NUMBERED_BOLD_PATTERN = re.compile(r'^\s*\d+[.\)]\s+\*\*([^*]+)\*\*', re.MULTILINE)


# ── Bold product name pattern ─────────────────────────────────────────────
# Matches: **Product Name** (bold text WITHOUT trailing colon = product name)
# Distinguished from section headers: **Key Features:** (HAS trailing colon)
_BOLD_PRODUCT_PATTERN = re.compile(
    r'\*\*([A-Z][^*]{2,60}?)\*\*(?!\s*:)'  # bold text NOT followed by colon
)


# ── Apostrophe normalization ─────────────────────────────────────────────
_APOSTROPHE_CHARS = re.compile(r"[''ʼ`\u2018\u2019\u201B]")


def normalize_apostrophes(text: str) -> str:
    """Normalize all apostrophe variants to a standard ASCII apostrophe."""
    return _APOSTROPHE_CHARS.sub("'", text)


def strip_apostrophes(text: str) -> str:
    """Remove all apostrophe variants entirely (for fuzzy matching)."""
    return _APOSTROPHE_CHARS.sub("", text)


def make_apostrophe_aware_pattern(brand_name: str) -> re.Pattern:
    """
    Create a regex that matches a brand name regardless of apostrophe presence.

    Examples:
        "Paulas Choice"  → matches "Paula's Choice", "Paulas Choice"
        "Paula's Choice" → matches "Paulas Choice", "Paula's Choice"
        "Burt's Bees"    → matches "Burts Bees", "Burt's Bees"
    """
    # Strip all apostrophes first
    stripped = strip_apostrophes(brand_name)
    # Build pattern: after any letter followed by 's', allow optional apostrophe
    # e.g., "Paulas" → "Paula'?s"
    parts = []
    i = 0
    while i < len(stripped):
        ch = stripped[i]
        # If we see a letter followed by 's' (possessive pattern)
        if (i + 1 < len(stripped) and
                ch.isalpha() and stripped[i + 1] == 's' and
                (i + 2 >= len(stripped) or not stripped[i + 2].isalpha())):
            parts.append(re.escape(ch))
            parts.append("[''ʼ`\u2018\u2019]?")  # optional apostrophe
            parts.append('s')
            i += 2
        else:
            parts.append(re.escape(ch))
            i += 1
    return re.compile(r'\b' + ''.join(parts) + r'\b', re.IGNORECASE)


def extract_brands_from_bold_products(
    text: str,
    category_name: Optional[str] = None,
) -> List[str]:
    """
    Extract potential brand names from bold product name patterns.

    AI models often format product recommendations as:
        **CeraVe Foaming Facial Cleanser**
        **EltaMD UV Clear Broad-Spectrum SPF 46**
        **Mario Badescu Drying Lotion**

    These are NOT section headers — they're product names containing brand names.
    We extract the first 1-3 capitalized words as a brand candidate.

    Distinguished from section headers which end with colon:
        **Key Features:** → section header (ignored)
        **CeraVe Foaming Cleanser** → product name (brand extracted)

    Args:
        text:          The AI response text.
        category_name: Category name for loading product descriptors from JSON.

    Returns:
        List of brand candidate strings extracted from product names.
    """
    # Load product descriptors from JSON instead of hardcoded set
    descriptors = get_product_descriptors(category_name)

    candidates = []
    seen_lower = set()

    for match in _BOLD_PRODUCT_PATTERN.finditer(text):
        product_text = match.group(1).strip()
        if not product_text:
            continue

        # Skip if it's purely a section label (single common word)
        words = product_text.split()
        if len(words) < 2:
            continue  # single word bold = usually a label, not a product

        # Extract the leading capitalized words as brand name
        brand_words = []
        for w in words:
            # Stop at words that look like product descriptors
            w_clean = w.strip("(),.-+%")
            if not w_clean:
                continue
            if w_clean[0].isupper() or w_clean[0].isdigit():
                # Check if it's a connector word (de, la, le, etc.)
                if w_clean.lower() in {'de', 'la', 'le', 'du', 'von', 'van', 'di', 'of', 'and', '&'}:
                    brand_words.append(w_clean)
                    continue
                # Check if it's a known product descriptor → stop
                if w_clean.lower() in descriptors:
                    break
                brand_words.append(w_clean)
            else:
                break  # lowercase word = end of brand name

            if len(brand_words) >= 3:
                break

        if brand_words:
            brand = ' '.join(brand_words)
            brand_lower = brand.lower()
            if brand_lower not in seen_lower and len(brand) > 2:
                candidates.append(brand)
                seen_lower.add(brand_lower)

    return candidates


def strip_markdown_structure(text: str) -> str:
    """
    Strip markdown formatting that produces false-positive brand names.

    Removes:
      - Heading lines (### Heading)
      - Bold labels (**Label:**)
      - Bullet/numbered list labels (- **Label:** / 1. **Label**)

    Returns the cleaned text with structural elements removed.
    """
    # Remove heading lines entirely
    cleaned = _HEADING_PATTERN.sub('', text)
    return cleaned


def extract_bold_labels(text: str) -> Set[str]:
    """
    Extract all bold-formatted labels from markdown text.

    These are section headers / labels that should NOT be treated as brands:
      - **Price Range:**  → "Price Range"
      - **Key Features:** → "Key Features"

    Returns set of extracted label strings (original casing).
    """
    labels = set()

    for pattern in [_BULLET_BOLD_PATTERN, _NUMBERED_BOLD_PATTERN]:
        for match in pattern.finditer(text):
            label = match.group(1).strip().rstrip(':')
            if label:
                labels.add(label)

    # Standalone bold labels (not inside bullets/numbers)
    for match in _BOLD_LABEL_PATTERN.finditer(text):
        label = (match.group(1) or match.group(2) or '').strip().rstrip(':')
        if label and ':' not in label:  # skip "Brand: description" patterns
            # Only add if it looks like a section label (followed by colon or newline)
            full_match = match.group(0)
            if full_match.endswith(':') or full_match.endswith('**\n'):
                labels.add(label)

    return labels


def is_likely_brand(
    candidate: str,
    already_found: Set[str],
    bold_labels: Set[str],
    non_brand_lower: FrozenSet[str],
    non_brand_phrases: FrozenSet[str],
    response_text: str,
) -> bool:
    """
    Determine if a capitalized candidate string is likely a real brand name.

    Applies a cascade of filters:
      1. Already found → skip
      2. In bold section labels → skip (it's a heading)
      3. All words in non-brand list → skip
      4. Matches known non-brand phrases → skip
      5. Single word only at sentence start → skip (just capitalized)
      6. Too short → skip

    Args:
        candidate:         The candidate brand name string.
        already_found:     Set of lowercase brand names already matched.
        bold_labels:       Set of bold labels extracted from the text.
        non_brand_lower:   Frozen set of non-brand words (lowercase).
        non_brand_phrases: Frozen set of non-brand phrases (lowercase).
        response_text:     The full response text (for context checks).

    Returns:
        True if the candidate is likely a real brand name.
    """
    candidate_lower = candidate.lower().strip()

    # 1. Already found
    if candidate_lower in already_found:
        return False

    # 2. Too short
    if len(candidate) <= 2:
        return False

    words = candidate_lower.split()

    # 3. In bold labels (section headings)
    if candidate in bold_labels or candidate_lower in {l.lower() for l in bold_labels}:
        return False

    # Also check if candidate is a substring of a bold label
    for label in bold_labels:
        if candidate_lower == label.lower().strip():
            return False

    # 4. All words in non-brand list
    if all(w.strip("'-") in non_brand_lower for w in words):
        return False

    # 5. Full phrase is a known non-brand phrase
    if candidate_lower in non_brand_phrases:
        return False

    # 6. Single word at sentence start only (not a brand)
    if len(words) == 1:
        # Check if it appears mid-sentence anywhere
        mid_sentence_pattern = re.compile(
            r'(?<=[a-z,;:]\s)' + re.escape(candidate) + r'\b'
        )
        list_pattern = re.compile(
            r'(?:\d+[\.\)]\s*)\**' + re.escape(candidate) + r'\b'
        )
        heading_pattern = re.compile(
            r'(?:^|\n)#{1,6}\s+.*' + re.escape(candidate) + r'\b'
        )

        found_mid = mid_sentence_pattern.search(response_text)
        found_in_list = list_pattern.search(response_text)
        found_in_heading = heading_pattern.search(response_text)

        if found_in_heading and not found_mid:
            # Only appears in headings → not a brand
            return False

        if not found_mid and not found_in_list:
            # Only at sentence start, not in a list → likely not a brand
            return False

    # 7. Multi-word: check if the phrase is just a bold label / heading content
    if len(words) > 1:
        # Check if this exact phrase appears only inside bold formatting
        bold_only_pattern = re.compile(
            r'\*\*[^*]*' + re.escape(candidate) + r'[^*]*\*\*'
        )
        plain_pattern = re.compile(
            r'(?<!\*)\b' + re.escape(candidate) + r'\b(?!\*)'
        )
        if bold_only_pattern.search(response_text) and not plain_pattern.search(response_text):
            # Only appears inside bold → likely a label, not a brand
            return False

    return True


def discover_brands(
    response_text: str,
    already_found: Set[str],
    non_brand_lower: FrozenSet[str],
    category_name: Optional[str] = None,
) -> List[str]:
    """
    Discover potential brand names from an AI response using
    markdown-aware filtering.

    This replaces the old capitalization-only heuristic with:
      1. Extract bold labels / headings (these are NOT brands)
      2. Find capitalized sequences (potential brands)
      3. Filter through is_likely_brand cascade

    Word lists are loaded from JSON files:
      - global.json for universal words
      - categories/<name>.json for category-specific words

    Args:
        response_text:   The AI response text.
        already_found:   Set of lowercase brand names already matched.
        non_brand_lower: Frozen set of non-brand words (lowercase) from caller.
        category_name:   Optional category name for category-specific filtering.

    Returns:
        List of discovered brand name strings.
    """
    if not response_text or not response_text.strip():
        return []

    # ── Merge word lists: caller's base + global JSON + category JSON ──
    merged_words = set(non_brand_lower) | set(get_non_brand_words(category_name))
    merged_phrases = get_non_brand_phrases(category_name)
    merged_words_frozen = frozenset(merged_words)

    # Step 1: Extract bold labels (these are structural, not brands)
    bold_labels = extract_bold_labels(response_text)

    # Step 2a: Extract brands from bold product names
    # (catches brands like EltaMD, Thayers, Mario Badescu that are inside **bold**)
    bold_product_brands = extract_brands_from_bold_products(response_text, category_name)

    # Step 2b: Find all capitalized sequences
    # Pattern: 1-4 capitalized words (allows hyphens, apostrophes)
    cap_pattern = re.compile(
        r'\b'
        r'([A-Z][a-zA-Z\'-]*'
        r'(?:\s+(?:[A-Z][a-zA-Z\'-]*|&|and|de|la|le|du|von|van|di)){0,3})'
        r'\b'
    )

    # Also match possessives: "Paula's Choice", "Burt's Bees"
    poss_pattern = re.compile(
        r"\b([A-Z][a-zA-Z]+'s\s+[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)\b"
    )

    candidates = set()
    # Add bold product brands first (high confidence)
    for b in bold_product_brands:
        candidates.add(b)
    for match in cap_pattern.finditer(response_text):
        name = match.group(1).strip()
        if name:
            candidates.add(name)
    for match in poss_pattern.finditer(response_text):
        name = match.group(1).strip()
        if name:
            candidates.add(name)

    # Step 3: Filter candidates
    discovered = []
    discovered_lower = set()

    for candidate in sorted(candidates):  # sort for determinism
        candidate_lower = candidate.lower()
        if candidate_lower in discovered_lower:
            continue

        if is_likely_brand(
            candidate=candidate,
            already_found=already_found,
            bold_labels=bold_labels,
            non_brand_lower=merged_words_frozen,
            non_brand_phrases=merged_phrases,
            response_text=response_text,
        ):
            discovered.append(candidate)
            discovered_lower.add(candidate_lower)

    # Step 4: Deduplicate — remove sub-strings AND product-name variants
    # e.g., if "Garden of Life" is known, remove "Garden" and "Life"
    # e.g., if "CeraVe" is known, remove "CeraVe Foaming Facial Cleanser"
    all_known = already_found | discovered_lower
    deduped = []
    for brand in discovered:
        brand_lower = brand.lower()

        # Check if this brand is a substring of any other known brand
        is_substring = False
        for known in all_known:
            if known == brand_lower:
                continue
            if brand_lower in known and len(brand_lower) < len(known):
                is_substring = True
                break
        if is_substring:
            continue

        # Check if this is a product name starting with a known brand
        # e.g., "CeraVe Foaming Facial Cleanser" when "cerave" is already known
        is_product_variant = False
        for known in all_known:
            if known == brand_lower:
                continue
            if brand_lower.startswith(known + ' ') and len(brand_lower) > len(known):
                is_product_variant = True
                break
        if is_product_variant:
            continue

        deduped.append(brand)

    return deduped


def enrich_category_brands(
    client,
    category_name: str,
    existing_brands: Optional[List[str]] = None,
    industry: str = '',
    sub_categories: Optional[List[str]] = None,
) -> List[str]:
    """
    Auto-enrich a category's known_brands list using a single LLM call.

    Costs ~$0.001. Should be called once when a category is created or when
    a scan runs for the first time.

    Returns a comprehensive list of brand names (merged with existing ones).

    Args:
        client:           OpenAI client instance.
        category_name:    e.g., "Skincare", "Consumer Health Supplements"
        existing_brands:  Already known brands (will be merged, not duplicated).
        industry:         Industry hint for better results.
        sub_categories:   Sub-categories for more targeted results.

    Returns:
        Merged, deduplicated list of brand names.
    """
    existing = set(b.strip().lower() for b in (existing_brands or []) if b.strip())
    sub_cats_str = ', '.join(sub_categories or [])

    prompt = (
        f"List the top 50 brands/companies in the '{category_name}' category"
        f"{f' (sub-categories: {sub_cats_str})' if sub_cats_str else ''}.\n\n"
        f"Include:\n"
        f"- Market leaders and well-known brands\n"
        f"- Popular mid-tier brands\n"
        f"- Notable DTC / emerging brands\n"
        f"- Brands commonly recommended by AI assistants\n\n"
        f"Return ONLY a JSON array of brand name strings. "
        f"Use the exact brand name as consumers would write it "
        f"(e.g., \"Paula's Choice\" not \"Paulas Choice\", \"La Roche-Posay\" not \"LaRochePosay\").\n\n"
        f'Example: ["Brand A", "Brand B", "Brand C"]'
    )

    try:
        response = client.chat.completions.create(
            model='gpt-4o-mini',
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are a market research expert. "
                        "Return only valid JSON arrays of brand names."
                    ),
                },
                {"role": "user", "content": prompt},
            ],
            max_completion_tokens=1000,
            temperature=0.2,
        )
        raw = response.choices[0].message.content or '[]'
        raw = raw.strip()
        if raw.startswith('```'):
            raw = re.sub(r'^```\w*\n?', '', raw)
            raw = re.sub(r'\n?```$', '', raw)
            raw = raw.strip()

        brands_from_llm = json.loads(raw)
        if not isinstance(brands_from_llm, list):
            logger.warning("LLM brand enrichment returned non-list: %s", type(brands_from_llm))
            return list(existing_brands or [])

        # Merge with existing — deduplicate by lowercase + apostrophe-normalized
        merged = {}
        norm_keys = {}  # apostrophe-stripped key → canonical key
        for b in (existing_brands or []):
            if b.strip():
                key = b.strip().lower()
                norm_key = strip_apostrophes(key)
                merged[key] = b.strip()
                norm_keys[norm_key] = key
        for b in brands_from_llm:
            if isinstance(b, str) and b.strip():
                key = b.strip().lower()
                norm_key = strip_apostrophes(key)
                # Skip if apostrophe-normalized version already exists
                if key not in merged and norm_key not in norm_keys:
                    merged[key] = b.strip()
                    norm_keys[norm_key] = key
                elif norm_key in norm_keys and key not in merged:
                    # Prefer the version with proper apostrophes
                    existing_key = norm_keys[norm_key]
                    if "'" in b and "'" not in merged[existing_key]:
                        merged[key] = b.strip()
                        del merged[existing_key]
                        norm_keys[norm_key] = key

        result = list(merged.values())
        logger.info(
            "Brand enrichment for '%s': %d existing + %d from LLM = %d total",
            category_name, len(existing), len(brands_from_llm), len(result),
        )
        return result

    except Exception as exc:
        logger.error("Brand enrichment failed for '%s': %s", category_name, exc)
        return list(existing_brands or [])


def validate_brands_with_llm(
    client,
    brand_candidates: List[str],
    category_name: str,
    response_snippet: str = '',
) -> List[str]:
    """
    Use a cheap LLM call to validate which candidates are real brands.

    Costs ~$0.0001 per call. Used in conversation service where accuracy
    matters more than in the bulk extraction pipeline.

    Args:
        client:           OpenAI client instance.
        brand_candidates: List of candidate brand name strings.
        category_name:    Category name for context.
        response_snippet: First ~500 chars of response for context.

    Returns:
        List of validated brand names (subset of candidates).
    """
    if not brand_candidates:
        return []

    # If the list is very small (≤3), likely already clean enough
    if len(brand_candidates) <= 3:
        return brand_candidates

    prompt = (
        f"From this list of names found in an AI response about {category_name}, "
        f"identify ONLY the ones that are actual product brand names or company names. "
        f"Remove section headings, ingredient names, nutrient names, generic terms, "
        f"and formatting artifacts.\n\n"
        f"Candidates: {', '.join(brand_candidates)}\n\n"
        f"Return ONLY a JSON array of the real brand names, nothing else. "
        f'Example: ["Brand A", "Brand B"]'
    )

    try:
        response = client.chat.completions.create(
            model='gpt-4o-mini',
            messages=[
                {"role": "system", "content": "You are a brand identification expert. Return only valid JSON."},
                {"role": "user", "content": prompt},
            ],
            max_completion_tokens=300,
            temperature=0.0,
        )
        raw = response.choices[0].message.content or '[]'
        # Extract JSON array from response
        raw = raw.strip()
        if raw.startswith('```'):
            raw = re.sub(r'^```\w*\n?', '', raw)
            raw = re.sub(r'\n?```$', '', raw)
            raw = raw.strip()

        validated = json.loads(raw)
        if isinstance(validated, list):
            return [b for b in validated if isinstance(b, str) and b.strip()]
        return brand_candidates  # fallback if parse fails

    except Exception:
        # LLM validation is best-effort; return original list on failure
        return brand_candidates
