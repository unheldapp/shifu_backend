"""
Web Discovery Service — sources real-world prompts from 4 internet channels.

Sources:
  1. Google Autocomplete (SerpAPI primary, free fallback)
  2. Google People Also Ask (SerpAPI primary, OpenAI web_search fallback)
  3. Reddit / Forum Mining (SerpAPI primary, Reddit JSON API fallback)
  4. Review Sites (SerpAPI primary, OpenAI web_search fallback)

After collection, a single LLM call classifies raw strings into
stage + dimension + prompt_type, then the existing quality pipeline filters them.
"""
import json
import logging
import re
from decimal import Decimal
from typing import Dict, Any, List, Optional
from urllib.parse import quote_plus

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

# Stage keywords used to seed web queries
_B2C_STAGE_KEYWORDS = {
    'Awareness': ['what is', 'best', 'top', 'how to choose'],
    'Research': ['reviews', 'comparison', 'guide', 'pros and cons'],
    'Compare': ['vs', 'versus', 'alternative to', 'compared to'],
    'Trust': ['safe', 'reliable', 'scam', 'legit', 'worth it'],
    'Buy': ['buy', 'discount', 'coupon', 'where to buy', 'pricing'],
}

_B2B_STAGE_KEYWORDS = {
    'Need Assessment': ['why need', 'benefits of', 'ROI', 'use cases'],
    'Vendor Discovery': ['top vendors', 'best platforms', 'solutions for'],
    'Evaluation': ['demo', 'trial', 'feature comparison', 'integration'],
    'Procurement': ['pricing', 'enterprise plan', 'contract', 'SLA'],
    'Deployment': ['implementation', 'onboarding', 'migration', 'training'],
}

# Confidence scores by source reliability
_SOURCE_CONFIDENCE = {
    'google_autocomplete': Decimal('0.75'),
    'google_paa': Decimal('0.70'),
    'reddit': Decimal('0.65'),
    'review_sites': Decimal('0.68'),
}


class WebDiscoveryService:
    """
    Discovers real-world prompts from internet sources and classifies them
    into the brand's decision space taxonomy.
    """

    def __init__(self):
        self.serpapi_key = getattr(settings, 'SERPAPI_KEY', '')
        self.openai_api_key = getattr(settings, 'OPENAI_API_KEY', '')
        self.max_per_dimension = getattr(settings, 'WEB_DISCOVERY_MAX_PER_DIMENSION', 5)
        self._openai_client = None

    @property
    def _has_serpapi(self) -> bool:
        return bool(self.serpapi_key)

    @property
    def _has_openai(self) -> bool:
        return bool(self.openai_api_key) and self.openai_api_key not in [
            'dummy-key-replace-me', 'your-actual-api-key-here',
        ]

    def _get_openai_client(self):
        if self._openai_client is None:
            from openai import OpenAI
            base_url = getattr(settings, 'OPENAI_BASE_URL', 'https://api.openai.com/v1')
            self._openai_client = OpenAI(
                api_key=self.openai_api_key,
                base_url=(base_url if base_url != 'https://api.openai.com/v1' else None),
            )
        return self._openai_client

    # ══════════════════════════════════════════════════════════════════════
    # PUBLIC API
    # ══════════════════════════════════════════════════════════════════════

    def discover(
        self,
        brand_name: str,
        stage_name: str,
        dimensions: List[Dict[str, str]],
        specific_category: str,
        target_market: str = 'B2C',
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Discover web-sourced prompts for a stage and classify them by dimension.

        Returns::
            {
                "Dimension A": [
                    {"text": "...", "confidence_score": Decimal, "source": "web_discovered", ...},
                    ...
                ],
                "Dimension B": [...],
            }
        """
        if not getattr(settings, 'WEB_DISCOVERY_ENABLED', 'true').lower() in ('true', '1', 'yes'):
            return {d['name']: [] for d in dimensions}

        # Build seed queries from brand + category + stage keywords
        stage_kws = _B2B_STAGE_KEYWORDS if target_market == 'B2B' else _B2C_STAGE_KEYWORDS
        keywords = stage_kws.get(stage_name, ['best', 'reviews', 'comparison'])

        # Collect raw strings from all 4 sources
        raw_strings: List[Dict[str, str]] = []  # [{text, origin}]

        try:
            autocomplete = self._google_autocomplete(brand_name, specific_category, keywords)
            raw_strings.extend({'text': s, 'origin': 'google_autocomplete'} for s in autocomplete)
        except Exception as exc:
            logger.warning("Google Autocomplete failed: %s", exc)

        try:
            paa = self._google_paa(brand_name, specific_category, stage_name, keywords)
            raw_strings.extend({'text': s, 'origin': 'google_paa'} for s in paa)
        except Exception as exc:
            logger.warning("Google PAA failed: %s", exc)

        try:
            reddit = self._reddit_mining(brand_name, specific_category, keywords)
            raw_strings.extend({'text': s, 'origin': 'reddit'} for s in reddit)
        except Exception as exc:
            logger.warning("Reddit mining failed: %s", exc)

        try:
            reviews = self._review_sites(brand_name, specific_category, keywords)
            raw_strings.extend({'text': s, 'origin': 'review_sites'} for s in reviews)
        except Exception as exc:
            logger.warning("Review sites failed: %s", exc)

        if not raw_strings:
            logger.info("Web discovery: no raw strings collected for %s / %s", brand_name, stage_name)
            return {d['name']: [] for d in dimensions}

        logger.info(
            "Web discovery: collected %d raw strings for %s / %s",
            len(raw_strings), brand_name, stage_name,
        )

        # Classify into dimensions via single LLM call
        classified = self._classify_strings(
            raw_strings, dimensions, specific_category, target_market, stage_name,
        )

        return classified

    # ══════════════════════════════════════════════════════════════════════
    # SOURCE 1: Google Autocomplete
    # ══════════════════════════════════════════════════════════════════════

    def _google_autocomplete(
        self, brand_name: str, specific_category: str, keywords: List[str],
    ) -> List[str]:
        """Get autocomplete suggestions from Google."""
        results = []
        seeds = [
            f"{brand_name} {kw}" for kw in keywords[:3]
        ] + [
            f"{specific_category} {kw}" for kw in keywords[:2]
        ]

        for seed in seeds:
            suggestions = self._fetch_autocomplete(seed)
            results.extend(suggestions)

        # Deduplicate
        seen = set()
        unique = []
        for s in results:
            s_lower = s.lower().strip()
            if s_lower not in seen and len(s) > 10:
                seen.add(s_lower)
                unique.append(s)
        return unique[:20]

    def _fetch_autocomplete(self, seed: str) -> List[str]:
        """Fetch autocomplete suggestions — SerpAPI primary, free fallback."""
        if self._has_serpapi:
            try:
                resp = requests.get(
                    'https://serpapi.com/search',
                    params={
                        'engine': 'google_autocomplete',
                        'q': seed,
                        'api_key': self.serpapi_key,
                    },
                    timeout=10,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    return [
                        s.get('value', '')
                        for s in data.get('suggestions', [])
                        if s.get('value')
                    ]
            except Exception as exc:
                logger.debug("SerpAPI autocomplete failed: %s", exc)

        # Free fallback: Google suggest API
        try:
            resp = requests.get(
                'http://suggestqueries.google.com/complete/search',
                params={'client': 'firefox', 'q': seed},
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                if isinstance(data, list) and len(data) >= 2:
                    return [s for s in data[1] if isinstance(s, str)]
        except Exception as exc:
            logger.debug("Google suggest fallback failed: %s", exc)

        return []

    # ══════════════════════════════════════════════════════════════════════
    # SOURCE 2: Google People Also Ask
    # ══════════════════════════════════════════════════════════════════════

    def _google_paa(
        self, brand_name: str, specific_category: str,
        stage_name: str, keywords: List[str],
    ) -> List[str]:
        """Get People Also Ask questions from Google."""
        queries = [
            f"{specific_category} {kw}" for kw in keywords[:3]
        ] + [
            f"{brand_name} {specific_category}",
        ]

        results = []
        for query in queries:
            questions = self._fetch_paa(query)
            results.extend(questions)

        seen = set()
        unique = []
        for q in results:
            q_lower = q.lower().strip()
            if q_lower not in seen and len(q) > 15:
                seen.add(q_lower)
                unique.append(q)
        return unique[:15]

    def _fetch_paa(self, query: str) -> List[str]:
        """Fetch PAA questions — SerpAPI primary, OpenAI web_search fallback."""
        if self._has_serpapi:
            try:
                resp = requests.get(
                    'https://serpapi.com/search',
                    params={
                        'engine': 'google',
                        'q': query,
                        'api_key': self.serpapi_key,
                    },
                    timeout=10,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    questions = []
                    for item in data.get('related_questions', []):
                        q = item.get('question', '')
                        if q:
                            questions.append(q)
                    if questions:
                        return questions
            except Exception as exc:
                logger.debug("SerpAPI PAA failed: %s", exc)

        # Fallback: OpenAI web_search
        if self._has_openai:
            try:
                client = self._get_openai_client()
                resp = client.responses.create(
                    model='gpt-5-mini',
                    tools=[{"type": "web_search"}],
                    input=(
                        f"What are the most common questions people ask about: {query}? "
                        "List only the questions, one per line, no numbering."
                    ),
                )
                text = resp.output_text or ''
                lines = [
                    line.strip().strip('- ').strip('•').strip()
                    for line in text.split('\n')
                    if line.strip() and len(line.strip()) > 15 and '?' in line
                ]
                return lines[:5]
            except Exception as exc:
                logger.debug("OpenAI PAA fallback failed: %s", exc)

        return []

    # ══════════════════════════════════════════════════════════════════════
    # SOURCE 3: Reddit / Forum Mining
    # ══════════════════════════════════════════════════════════════════════

    def _reddit_mining(
        self, brand_name: str, specific_category: str, keywords: List[str],
    ) -> List[str]:
        """Extract discussion topics from Reddit."""
        queries = [
            f"{brand_name} {specific_category}",
            f"{specific_category} {keywords[0]}" if keywords else specific_category,
        ]

        results = []
        for query in queries:
            titles = self._fetch_reddit(query)
            results.extend(titles)

        seen = set()
        unique = []
        for t in results:
            t_lower = t.lower().strip()
            if t_lower not in seen and len(t) > 15:
                seen.add(t_lower)
                unique.append(t)
        return unique[:15]

    def _fetch_reddit(self, query: str) -> List[str]:
        """Fetch Reddit posts — SerpAPI primary, Reddit JSON API fallback."""
        if self._has_serpapi:
            try:
                resp = requests.get(
                    'https://serpapi.com/search',
                    params={
                        'engine': 'google',
                        'q': f'{query} site:reddit.com',
                        'api_key': self.serpapi_key,
                        'num': 10,
                    },
                    timeout=10,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    titles = []
                    for result in data.get('organic_results', []):
                        title = result.get('title', '')
                        snippet = result.get('snippet', '')
                        if title and 'reddit' in result.get('link', '').lower():
                            # Clean Reddit title formatting
                            title = re.sub(r'^r/\w+\s*[-:]\s*', '', title)
                            titles.append(title)
                        if snippet and len(snippet) > 20:
                            titles.append(snippet)
                    if titles:
                        return titles[:10]
            except Exception as exc:
                logger.debug("SerpAPI Reddit failed: %s", exc)

        # Fallback: Reddit JSON API
        try:
            resp = requests.get(
                'https://www.reddit.com/search.json',
                params={'q': query, 'sort': 'relevance', 'limit': 10},
                headers={'User-Agent': 'MarketingResearch/1.0'},
                timeout=10,
            )
            if resp.status_code == 200:
                data = resp.json()
                titles = []
                for child in data.get('data', {}).get('children', []):
                    post = child.get('data', {})
                    title = post.get('title', '')
                    if title and len(title) > 15:
                        titles.append(title)
                    # Also grab selftext first sentence as a question candidate
                    selftext = post.get('selftext', '')
                    if selftext:
                        first_sentence = selftext.split('.')[0].strip()
                        if len(first_sentence) > 20 and '?' in first_sentence:
                            titles.append(first_sentence)
                return titles[:10]
        except Exception as exc:
            logger.debug("Reddit JSON API fallback failed: %s", exc)

        return []

    # ══════════════════════════════════════════════════════════════════════
    # SOURCE 4: Review Sites
    # ══════════════════════════════════════════════════════════════════════

    def _review_sites(
        self, brand_name: str, specific_category: str, keywords: List[str],
    ) -> List[str]:
        """Extract review snippets and comparison queries from review sites."""
        queries = [
            f"{brand_name} reviews",
            f"{specific_category} comparison {keywords[0]}" if keywords else f"{specific_category} comparison",
        ]

        results = []
        for query in queries:
            snippets = self._fetch_review_sites(query, brand_name, specific_category)
            results.extend(snippets)

        seen = set()
        unique = []
        for s in results:
            s_lower = s.lower().strip()
            if s_lower not in seen and len(s) > 15:
                seen.add(s_lower)
                unique.append(s)
        return unique[:15]

    def _fetch_review_sites(
        self, query: str, brand_name: str, specific_category: str,
    ) -> List[str]:
        """Fetch review site content — SerpAPI primary, OpenAI web_search fallback."""
        if self._has_serpapi:
            try:
                resp = requests.get(
                    'https://serpapi.com/search',
                    params={
                        'engine': 'google',
                        'q': f'{query} site:g2.com OR site:capterra.com OR site:trustpilot.com',
                        'api_key': self.serpapi_key,
                        'num': 10,
                    },
                    timeout=10,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    snippets = []
                    for result in data.get('organic_results', []):
                        title = result.get('title', '')
                        snippet = result.get('snippet', '')
                        if title:
                            snippets.append(title)
                        if snippet and len(snippet) > 20:
                            snippets.append(snippet)
                    if snippets:
                        return snippets[:10]
            except Exception as exc:
                logger.debug("SerpAPI review sites failed: %s", exc)

        # Fallback: OpenAI web_search
        if self._has_openai:
            try:
                client = self._get_openai_client()
                resp = client.responses.create(
                    model='gpt-5-mini',
                    tools=[{"type": "web_search"}],
                    input=(
                        f"Find common review themes, comparisons, and user questions about "
                        f"{brand_name} in {specific_category} from review sites like G2, "
                        f"Capterra, and Trustpilot. "
                        f"List the main themes and questions users raise, one per line."
                    ),
                )
                text = resp.output_text or ''
                lines = [
                    line.strip().strip('- ').strip('•').strip('*').strip()
                    for line in text.split('\n')
                    if line.strip() and len(line.strip()) > 15
                ]
                return lines[:8]
            except Exception as exc:
                logger.debug("OpenAI review sites fallback failed: %s", exc)

        return []

    # ══════════════════════════════════════════════════════════════════════
    # CLASSIFICATION: Map raw strings → dimensions
    # ══════════════════════════════════════════════════════════════════════

    def _classify_strings(
        self,
        raw_strings: List[Dict[str, str]],
        dimensions: List[Dict[str, str]],
        specific_category: str,
        target_market: str,
        stage_name: str,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Single LLM call to classify raw web strings into dimensions.
        Returns dict of dimension_name → list of prompt dicts.
        """
        result: Dict[str, List[Dict[str, Any]]] = {d['name']: [] for d in dimensions}

        if not self._has_openai:
            # Without LLM, do basic keyword matching
            return self._keyword_classify_fallback(raw_strings, dimensions)

        dim_descriptions = "\n".join(
            f"  - {d['name']}: {d.get('description', 'N/A')}"
            for d in dimensions
        )

        # Build numbered list of raw strings
        numbered = "\n".join(
            f"{i+1}. {item['text']}"
            for i, item in enumerate(raw_strings[:60])  # Cap at 60 to stay within token limits
        )

        system = (
            "You are a prompt classifier. Given a list of raw search queries/questions from the internet, "
            "classify each one into the most appropriate dimension and prompt type.\n\n"
            "Return ONLY valid JSON — an array of objects with keys: "
            "\"index\" (1-based), \"dimension\" (exact dimension name or \"discard\"), "
            "\"prompt_type\" (\"generic\" or \"exploratory\").\n"
            "Discard strings that don't cleanly map to any dimension, are too vague, "
            "or are not useful as search prompts."
        )

        user = f"""CONTEXT:
- Category: {specific_category}
- Market: {target_market}
- Stage: {stage_name}

AVAILABLE DIMENSIONS:
{dim_descriptions}

RAW STRINGS TO CLASSIFY:
{numbered}

Classify each string. Return JSON array."""

        try:
            client = self._get_openai_client()
            generation_model = getattr(settings, 'OPENAI_GENERATION_MODEL', 'gpt-5-mini')
            resp = client.chat.completions.create(
                model=generation_model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                max_tokens=2000,
                temperature=0.3,
            )
            content = resp.choices[0].message.content or ''
            classifications = self._safe_json(content)

            if not isinstance(classifications, list):
                logger.warning("Classification returned non-list: %s", type(classifications))
                return self._keyword_classify_fallback(raw_strings, dimensions)

            dim_names = {d['name'] for d in dimensions}

            for item in classifications:
                if not isinstance(item, dict):
                    continue
                idx = item.get('index', 0) - 1
                dim_name = item.get('dimension', 'discard')
                prompt_type = item.get('prompt_type', 'generic')

                if dim_name == 'discard' or dim_name not in dim_names:
                    continue
                if idx < 0 or idx >= len(raw_strings):
                    continue
                if len(result[dim_name]) >= self.max_per_dimension:
                    continue

                raw = raw_strings[idx]
                text = raw['text'].strip()
                origin = raw['origin']

                if prompt_type not in ('generic', 'exploratory'):
                    prompt_type = 'generic'

                result[dim_name].append({
                    'text': text,
                    'prompt_type': prompt_type,
                    'prompt_set_role': 'exploratory',
                    'source': 'web_discovered',
                    'confidence_score': _SOURCE_CONFIDENCE.get(origin, Decimal('0.65')),
                    'confidence_inputs': {
                        'web_source': origin,
                        'classification': 'llm',
                    },
                    'intent_type': 'explain',  # Will be re-classified by pipeline
                    'metadata': {'web_origin': origin},
                })

        except Exception as exc:
            logger.warning("LLM classification failed: %s — falling back to keyword matching", exc)
            return self._keyword_classify_fallback(raw_strings, dimensions)

        total = sum(len(v) for v in result.values())
        logger.info("Web discovery classified %d prompts across %d dimensions", total, len(dimensions))
        return result

    def _keyword_classify_fallback(
        self,
        raw_strings: List[Dict[str, str]],
        dimensions: List[Dict[str, str]],
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Basic keyword matching when LLM is unavailable.
        Distributes strings round-robin across dimensions.
        """
        result: Dict[str, List[Dict[str, Any]]] = {d['name']: [] for d in dimensions}
        dim_names = [d['name'] for d in dimensions]

        for i, raw in enumerate(raw_strings):
            text = raw['text'].strip()
            if len(text) < 15:
                continue

            # Try keyword matching against dimension names
            matched_dim = None
            text_lower = text.lower()
            for d in dimensions:
                dim_words = d['name'].lower().split()
                if any(w in text_lower for w in dim_words if len(w) > 3):
                    matched_dim = d['name']
                    break

            # Round-robin fallback
            if not matched_dim:
                matched_dim = dim_names[i % len(dim_names)]

            if len(result[matched_dim]) >= self.max_per_dimension:
                continue

            origin = raw['origin']
            result[matched_dim].append({
                'text': text,
                'prompt_type': 'generic',
                'prompt_set_role': 'exploratory',
                'source': 'web_discovered',
                'confidence_score': _SOURCE_CONFIDENCE.get(origin, Decimal('0.60')),
                'confidence_inputs': {
                    'web_source': origin,
                    'classification': 'keyword',
                },
                'intent_type': 'explain',
                'metadata': {'web_origin': origin},
            })

        return result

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
                    if text[i] == ch:
                        depth += 1
                    elif text[i] == end_ch:
                        depth -= 1
                        if depth == 0:
                            try:
                                return json.loads(text[start:i + 1])
                            except json.JSONDecodeError:
                                break
        return []
