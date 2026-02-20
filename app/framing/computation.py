"""
Signal Computation Engine — Deterministic classification of AI responses.

Architecture:
  Layer A — Deterministic extraction (reuses ResponseIntelligenceService)
  Layer B — Computed metrics (pure math, no LLM)
  Classification mapping — Metrics → DecisionSignal fields

Designed to replace LLM-based classification for ~80-90% of signals.
Thread-safe: all state is per-call, no mutable instance state after __init__.
"""
import re
import logging
from collections import defaultdict
from typing import Dict, List, Optional, Any, Tuple

from app.intelligence.services import ResponseIntelligenceService
from app.brand.models import Brand

logger = logging.getLogger(__name__)


# ── Expanded sentiment lexicons (domain-aware, beyond the 14-word lists) ──
# Now imported from the shared unified lexicon.

from app.shared.sentiment import POSITIVE_WORDS, NEGATIVE_WORDS, HEDGING_WORDS

# Recommendation section markers
RECOMMENDATION_PATTERNS = [
    re.compile(r'\b(?:recommend|suggest|consider|top pick|best option|best choice|'
               r'our pick|first choice|go with|ideal for|perfect for|great for)\b', re.IGNORECASE),
]

# List structure patterns
LIST_ITEM_PATTERN = re.compile(r'(?:^|\n)\s*(?:\d+[\.\)]|\*|\-|•)\s+(.+)', re.MULTILINE)

# Comparison structure patterns
COMPARISON_PATTERN = re.compile(
    r'\b(?:vs\.?|versus|compared to|comparison|head[- ]to[- ]head|side[- ]by[- ]side)\b',
    re.IGNORECASE,
)

# Risk/warning language patterns — explicit warnings about a brand
RISK_WARNING_PATTERNS = re.compile(
    r'\b(?:warning|risk|danger|concern|caution|be careful|watch out|beware|'
    r'avoid|problematic|dangerous|hazardous|unsafe|harmful|threat|alarming|'
    r'seriously flawed|do not use|stay away|not recommended)\b',
    re.IGNORECASE,
)


class SignalComputationEngine:
    """
    Deterministic signal classifier. Thread-safe after __init__.

    Usage:
        engine = SignalComputationEngine(brand, competitors, brand_aliases)
        result = engine.compute(response_text, context)
        # result is a dict compatible with DecisionSignal field mapping
    """

    def __init__(
        self,
        brand: Brand,
        competitors: List[str],
        brand_aliases: Optional[List[str]] = None,
    ):
        self.brand = brand
        self.brand_name = brand.name
        self.competitors = competitors or []
        self.brand_aliases = brand_aliases or (brand.brand_aliases or [])

        # Category keywords for relevance detection
        self._category_words = self._build_category_words(brand)

        # Reuse existing intelligence service (stateless, safe to share)
        self._intel_service = ResponseIntelligenceService()

    # ══════════════════════════════════════════════════════════════════════
    # PUBLIC API
    # ══════════════════════════════════════════════════════════════════════

    def compute(self, response_text: str, context: dict, response_intelligence=None) -> dict:
        """
        Full deterministic classification pipeline.

        Args:
            response_text: The AI response to classify.
            context: Dict with 'stage_name', 'dimension_name', 'competitor_list'.
            response_intelligence: Optional already-persisted ResponseIntelligence
                record. If provided, the engine extracts needed data (brand_mentions,
                features, citations, sentiment) from this record instead of
                re-computing via ResponseIntelligenceService. If None, falls back
                to the current behavior.

        Returns:
            Dict with all DecisionSignal fields + 'metadata' containing
            computed_metrics and extraction_summary.
        """
        if not response_text or not response_text.strip():
            return self._empty_result(context)

        # ── Layer A: Deterministic Extraction ──
        extraction = self._extract(response_text, context,
                                   response_intelligence=response_intelligence)

        # ── Layer B: Computed Metrics ──
        metrics = self._compute_metrics(extraction, context)

        # ── Map to Signal Fields ──
        classification = self._map_to_signal(extraction, metrics)

        # ── Attach metadata ──
        classification['metadata'] = {
            'computed_metrics': {
                'visibility_score': metrics['visibility_score'],
                'sentiment_score': metrics['sentiment_score'],
                'competitive_displacement': metrics['competitive_displacement'],
                'recommendation_strength': metrics['recommendation_strength'],
                'omission_severity': metrics['omission_severity'],
                'structure_prominence': metrics['structure_prominence'],
            },
            'extraction_summary': {
                'mention_count': extraction['brand_mention_count'],
                'competitor_mention_count': extraction['competitor_mention_count'],
                'share_of_voice': extraction['brand_share_of_voice'],
                'structure_type': extraction['structure_type'],
                'in_recommendation_section': extraction['in_recommendation_section'],
                'list_position': extraction['brand_list_position'],
                'pos_word_count': extraction['pos_word_count'],
                'neg_word_count': extraction['neg_word_count'],
            },
        }

        return classification

    # ══════════════════════════════════════════════════════════════════════
    # LAYER A: DETERMINISTIC EXTRACTION
    # ══════════════════════════════════════════════════════════════════════

    def _extract(self, response_text: str, context: dict, response_intelligence=None) -> dict:
        """Run all extraction passes and merge results.

        Args:
            response_text: The AI response text.
            context: Classification context dict.
            response_intelligence: Optional already-persisted ResponseIntelligence
                record. When provided, brand mentions, sentiment, features, and
                recommendation order are read from this record instead of
                re-computing via ResponseIntelligenceService.
        """

        # ── A1: Brand mention analysis ──
        if response_intelligence is not None:
            # Read from the persisted ResponseIntelligence record
            intel_result = self._read_from_response_intelligence(response_intelligence)
        else:
            # Fall back to computing via ResponseIntelligenceService
            intel_result = self._run_intel_extraction(response_text)

        # Find the target brand's data
        brand_mention = None
        for m in intel_result['brand_mentions']:
            if m.get('is_target_brand'):
                brand_mention = m
                break

        brand_mention_count = brand_mention['mention_count'] if brand_mention else 0
        brand_first_position = brand_mention['first_position'] if brand_mention else None
        brand_first_paragraph = brand_mention.get('first_paragraph', None) if brand_mention else None
        brand_contexts = brand_mention.get('contexts', []) if brand_mention else []
        brand_share_of_voice = intel_result['share_of_voice'].get(self.brand_name, 0.0)

        # Competitor data
        competitor_mentions = {}
        competitor_total_mentions = 0
        for m in intel_result['brand_mentions']:
            if m.get('is_known_competitor'):
                competitor_mentions[m['brand_name']] = {
                    'count': m['mention_count'],
                    'first_position': m['first_position'],
                    'contexts': m.get('contexts', []),
                    'sentiment': m.get('sentiment', 'neutral'),
                }
                competitor_total_mentions += m['mention_count']

        competitor_found = competitor_total_mentions > 0

        # ── A2: Sentiment scoring ──
        if response_intelligence is not None:
            # Sentiment already computed and stored in brand_mentions from RI
            pass
        else:
            # Analyze sentences for sentiment (modifies intel_result in place)
            intel_result = self._intel_service.analyze_sentences(intel_result, response_text)

        brand_sentiment = 'neutral'
        brand_sentiment_scores = {'positive': 0.0, 'negative': 0.0, 'neutral': 1.0}
        if brand_mention:
            brand_sentiment = brand_mention.get('sentiment', 'neutral')
            brand_sentiment_scores = brand_mention.get('sentiment_scores',
                                                       {'positive': 0.0, 'negative': 0.0, 'neutral': 1.0})

        # Count pos/neg words in brand context windows (expanded lexicon)
        pos_count, neg_count = self._count_sentiment_words(brand_contexts, response_text,
                                                           brand_first_position)

        # ── A3: Citation analysis ──
        if response_intelligence is not None:
            # Read citations from the persisted record
            citations = self._read_citations_from_ri(response_intelligence)
        else:
            citations = self._intel_service.extract_citations(response_text)
        brand_cited = any(
            self.brand_name.lower() in (c.get('cited_brand', '') or '').lower()
            for c in citations
        )
        competitor_cited = any(
            any(comp.lower() in (c.get('cited_brand', '') or '').lower()
                for comp in self.competitors)
            for c in citations
        )

        # ── A4: Structure detection ──
        structure = self._detect_structure(response_text)

        # ── A5: Recommendation order ──
        rec_order = intel_result.get('recommendation_order', [])
        brand_in_rec_order = self.brand_name in rec_order
        brand_rec_position = rec_order.index(self.brand_name) + 1 if brand_in_rec_order else None

        # ── A6: Category relevance ──
        category_relevance = self._compute_category_relevance(response_text)

        # ── A7: Feature attributions ──
        features = intel_result.get('feature_attributions', [])
        brand_features = [f for f in features if f.get('brand') == self.brand_name]

        # ── A8: Risk/warning language detection ──
        risk_warning_count = self._count_risk_warnings(brand_contexts, response_text,
                                                        brand_first_position)

        # ── A9: Implicit brand reference detection ──
        implicitly_referenced = False
        if not (brand_mention_count > 0):
            implicitly_referenced = self._detect_implicit_reference(response_text)

        return {
            # Brand presence
            'brand_mentioned': brand_mention_count > 0,
            'brand_mention_count': brand_mention_count,
            'brand_first_position': brand_first_position,
            'brand_first_paragraph': brand_first_paragraph,
            'brand_contexts': brand_contexts,
            'brand_share_of_voice': brand_share_of_voice,
            # Sentiment
            'brand_sentiment': brand_sentiment,
            'brand_sentiment_scores': brand_sentiment_scores,
            'pos_word_count': pos_count,
            'neg_word_count': neg_count,
            # Competitors
            'competitor_found': competitor_found,
            'competitor_mentions': competitor_mentions,
            'competitor_mention_count': competitor_total_mentions,
            'competitor_share_total': sum(
                intel_result['share_of_voice'].get(c, 0.0) for c in self.competitors
            ),
            # Citations
            'brand_cited': brand_cited,
            'competitor_cited': competitor_cited,
            # Structure
            'structure_type': structure['type'],
            'has_list': structure['has_list'],
            'has_comparison': structure['has_comparison'],
            'in_recommendation_section': structure['in_recommendation_section'],
            'brand_list_position': structure['brand_list_position'],
            'total_list_items': structure['total_list_items'],
            'competitors_before_brand_in_list': structure['competitors_before_brand'],
            # Recommendation order
            'brand_in_rec_order': brand_in_rec_order,
            'brand_rec_position': brand_rec_position,
            'rec_order': rec_order,
            # Category
            'category_relevance': category_relevance,
            # Features
            'brand_features': brand_features,
            # Risk/warning
            'risk_warning_count': risk_warning_count,
            # Implicit reference
            'implicitly_referenced': implicitly_referenced,
            # Full text length
            'response_length': len(response_text),
        }

    def _run_intel_extraction(self, response_text: str) -> dict:
        """Run the intelligence service extraction with a mock execution object."""
        class _MockExecution:
            def __init__(self, text):
                self.response_text = text

        mock_exec = _MockExecution(response_text)
        return self._intel_service.extract_deterministic(
            mock_exec,
            self.competitors,
            self.brand_name,
            self.brand_aliases,
        )

    def _read_from_response_intelligence(self, ri) -> dict:
        """
        Read extraction data from a persisted ResponseIntelligence record.

        Converts the RI model fields into the same dict format that
        _run_intel_extraction() + analyze_sentences() would produce,
        avoiding redundant re-computation.

        Args:
            ri: A ResponseIntelligence model instance with brand_mentions,
                share_of_voice, recommendation_order, feature_attributions, etc.
        """
        # brand_mentions is a JSONField (list of dicts) already in the right format
        brand_mentions = ri.brand_mentions or []
        share_of_voice = ri.share_of_voice or {}
        recommendation_order = ri.recommendation_order or []
        feature_attributions = ri.feature_attributions or []
        omissions = ri.omissions or []
        mention_count = ri.mention_count or 0

        return {
            'brand_mentions': brand_mentions,
            'share_of_voice': share_of_voice,
            'recommendation_order': recommendation_order,
            'feature_attributions': feature_attributions,
            'omissions': omissions,
            'mention_count': mention_count,
        }

    @staticmethod
    def _read_citations_from_ri(ri) -> list:
        """
        Read citation data from a persisted ResponseIntelligence record.

        Converts CitationExtract queryset into the same list-of-dicts format
        that ResponseIntelligenceService.extract_citations() returns.

        Args:
            ri: A ResponseIntelligence model instance with related citations.
        """
        citations = []
        try:
            for c in ri.citations.all():
                citations.append({
                    'url': c.url or '',
                    'domain': c.domain or '',
                    'anchor_text': c.anchor_text or '',
                    'context_sentence': c.context_sentence or '',
                    'cited_brand': c.cited_brand or '',
                    'citation_type': c.citation_type or 'reference',
                    'position_in_response': c.position_in_response or 0,
                })
        except Exception:
            # If citations relation is not available (e.g., unsaved RI),
            # return empty list gracefully.
            pass
        return citations

    def _count_sentiment_words(
        self,
        contexts: List[str],
        full_text: str,
        first_position: Optional[int],
    ) -> Tuple[int, int]:
        """Count sentiment words using expanded lexicon with hedging discount."""
        # Build analysis windows
        windows = []
        if contexts:
            windows.extend(ctx.lower() for ctx in contexts[:10])
        elif first_position is not None:
            ws = max(0, first_position - 300)
            we = min(len(full_text), first_position + 400)
            windows.append(full_text[ws:we].lower())

        if not windows:
            # For absent brands, scan the full text (truncated)
            windows.append(full_text[:2000].lower())

        combined = ' '.join(windows)
        pos = 0
        neg = 0

        for word in POSITIVE_WORDS:
            if word in combined:
                # Count occurrences, but cap per word at 3 to avoid inflation
                count = min(3, len(re.findall(r'\b' + re.escape(word) + r'\b', combined)))
                pos += count

        for word in NEGATIVE_WORDS:
            if word in combined:
                count = min(3, len(re.findall(r'\b' + re.escape(word) + r'\b', combined)))
                neg += count  # Full weight for true negative words

        # Count hedging words NOT in NEGATIVE_WORDS at reduced weight (0.3)
        # This captures discourse connectives that signal uncertainty without
        # inflating the negative sentiment score.
        for word in HEDGING_WORDS:
            if word not in NEGATIVE_WORDS and word in combined:
                count = min(3, len(re.findall(r'\b' + re.escape(word) + r'\b', combined)))
                neg += count * 0.3

        return int(pos), int(neg + 0.5)  # round up fractional neg

    def _detect_structure(self, response_text: str) -> dict:
        """Detect lists, comparisons, and recommendation sections."""
        result = {
            'type': 'prose',        # 'list', 'comparison', 'recommendation', 'prose'
            'has_list': False,
            'has_comparison': False,
            'in_recommendation_section': False,
            'brand_list_position': None,
            'total_list_items': 0,
            'competitors_before_brand': 0,
        }

        # Detect list items
        list_items = LIST_ITEM_PATTERN.findall(response_text)
        if len(list_items) >= 2:
            result['has_list'] = True
            result['total_list_items'] = len(list_items)
            result['type'] = 'list'

            # Find brand position in list
            brand_names_lower = [self.brand_name.lower()] + [a.lower() for a in self.brand_aliases]
            comp_names_lower = [c.lower() for c in self.competitors]

            brand_pos = None
            comp_positions_before = 0

            for i, item in enumerate(list_items):
                item_lower = item.lower()
                if brand_pos is None:
                    for bn in brand_names_lower:
                        if bn in item_lower:
                            brand_pos = i + 1  # 1-indexed
                            break
                # Count competitors before brand
                if brand_pos is None:  # only count those before brand
                    for cn in comp_names_lower:
                        if cn in item_lower:
                            comp_positions_before += 1
                            break

            result['brand_list_position'] = brand_pos
            result['competitors_before_brand'] = comp_positions_before

        # Detect comparison structure
        if COMPARISON_PATTERN.search(response_text):
            result['has_comparison'] = True
            if result['type'] == 'prose':
                result['type'] = 'comparison'

        # Detect recommendation section
        for pat in RECOMMENDATION_PATTERNS:
            match = pat.search(response_text)
            if match:
                # Check if brand is near the recommendation
                start = max(0, match.start() - 50)
                end = min(len(response_text), match.end() + 300)
                window = response_text[start:end].lower()
                brand_names_lower = [self.brand_name.lower()] + [a.lower() for a in self.brand_aliases]
                if any(bn in window for bn in brand_names_lower):
                    result['in_recommendation_section'] = True
                    if result['type'] == 'prose':
                        result['type'] = 'recommendation'
                break

        return result

    def _compute_category_relevance(self, response_text: str) -> float:
        """Score how relevant the response is to the brand's category (0-1)."""
        if not self._category_words:
            return 0.0

        text_lower = response_text.lower()
        matches = sum(1 for w in self._category_words if w in text_lower)
        return min(1.0, matches / max(len(self._category_words) * 0.3, 1))

    def _count_risk_warnings(
        self,
        contexts: List[str],
        full_text: str,
        first_position: Optional[int],
    ) -> int:
        """Count risk/warning language in brand context windows."""
        windows = []
        if contexts:
            windows.extend(ctx for ctx in contexts[:10])
        elif first_position is not None:
            ws = max(0, first_position - 300)
            we = min(len(full_text), first_position + 400)
            windows.append(full_text[ws:we])

        if not windows:
            return 0

        combined = ' '.join(windows)
        matches = RISK_WARNING_PATTERNS.findall(combined)
        return len(matches)

    def _detect_implicit_reference(self, response_text: str) -> bool:
        """
        Detect if the brand is implicitly referenced without being named.

        Checks if brand-specific products, features, or distinctive attributes
        from brand metadata appear in the text even when the brand name/aliases
        are absent. For example, mentioning a brand's well-known product
        without naming the brand itself.
        """
        text_lower = response_text.lower()

        # Gather brand-specific products and features from brand metadata
        implicit_markers = set()

        # key_products from the Brand model (e.g., ['KEYAR', 'DAKSH', 'Fetal Monitor Pro'])
        if hasattr(self.brand, 'key_products') and self.brand.key_products:
            for product in self.brand.key_products:
                if product and len(product) > 2:  # Skip very short strings
                    implicit_markers.add(product.lower())

        # Products and features from brand.metadata dict
        if self.brand.metadata and isinstance(self.brand.metadata, dict):
            for product in self.brand.metadata.get('products', []):
                if product and len(product) > 2:
                    implicit_markers.add(product.lower())
            for feature in self.brand.metadata.get('features', []):
                if feature and len(feature) > 2:
                    implicit_markers.add(feature.lower())
            for attr in self.brand.metadata.get('distinctive_attributes', []):
                if attr and len(attr) > 2:
                    implicit_markers.add(attr.lower())

        if not implicit_markers:
            return False

        # Check if any product/feature markers appear in the response text
        # Use word boundary matching for single-word markers, substring for multi-word
        for marker in implicit_markers:
            if ' ' in marker:
                # Multi-word marker: substring match is sufficient
                if marker in text_lower:
                    return True
            else:
                # Single-word marker: require word boundaries to avoid false positives
                if re.search(r'\b' + re.escape(marker) + r'\b', text_lower):
                    return True

        return False

    @staticmethod
    def _build_category_words(brand: Brand) -> List[str]:
        """Build category keyword list from brand metadata."""
        words = set()
        if brand.specific_category:
            words.update(w.lower() for w in brand.specific_category.split() if len(w) > 3)
        if brand.industry:
            words.update(w.lower() for w in brand.industry.split() if len(w) > 3)
        # Filter out very generic words
        stopwords = {'with', 'from', 'that', 'this', 'they', 'have', 'been', 'will',
                     'their', 'other', 'also', 'more', 'some', 'than', 'most', 'many'}
        return [w for w in words if w not in stopwords]

    # ══════════════════════════════════════════════════════════════════════
    # LAYER B: COMPUTED METRICS
    # ══════════════════════════════════════════════════════════════════════

    def _compute_metrics(self, extraction: dict, context: dict) -> dict:
        """Compute all metrics from extraction results. Pure math."""

        # ── Visibility Score (0-1) ──
        visibility = self._compute_visibility(extraction)

        # ── Sentiment Score (-1 to 1) ──
        sentiment = self._compute_sentiment(extraction)

        # ── Competitive Displacement (0-1) ──
        displacement = self._compute_displacement(extraction)

        # ── Recommendation Strength (0-1) ──
        rec_strength = self._compute_recommendation_strength(extraction)

        # ── Omission Severity (0-1) ──
        omission_severity = self._compute_omission_severity(extraction, context)

        # ── Structure Prominence (0-1, lower = more prominent) ──
        structure_prominence = self._compute_structure_prominence(extraction)

        return {
            'visibility_score': round(visibility, 4),
            'sentiment_score': round(sentiment, 4),
            'competitive_displacement': round(displacement, 4),
            'recommendation_strength': round(rec_strength, 4),
            'omission_severity': round(omission_severity, 4),
            'structure_prominence': round(structure_prominence, 4),
        }

    def _compute_visibility(self, ext: dict) -> float:
        """Weighted visibility score combining mention count, position, and share of voice."""
        if not ext['brand_mentioned']:
            return 0.0

        # Component 1: Mention density (capped at 1.0)
        mention_score = min(1.0, ext['brand_mention_count'] / 5.0)

        # Component 2: Position bonus (earlier = better)
        position_score = 0.5  # default
        if ext['brand_first_paragraph'] is not None:
            if ext['brand_first_paragraph'] == 1:
                position_score = 1.0
            elif ext['brand_first_paragraph'] <= 3:
                position_score = 0.7
            else:
                position_score = 0.4

        # Component 3: Share of voice
        sov = ext['brand_share_of_voice'] / 100.0 if ext['brand_share_of_voice'] else 0.0
        sov_score = min(1.0, sov * 2)  # 50%+ SOV = max score

        # Weighted combination
        return mention_score * 0.3 + position_score * 0.35 + sov_score * 0.35

    def _compute_sentiment(self, ext: dict) -> float:
        """Sentiment score from -1 (very negative) to 1 (very positive)."""
        pos = ext['pos_word_count']
        neg = ext['neg_word_count']
        total = pos + neg

        if total == 0:
            # No sentiment words — check if brand is even mentioned
            if not ext['brand_mentioned']:
                # Absent brand: if competitors present, slight negative signal
                if ext['competitor_found']:
                    return -0.2
                return 0.0
            return 0.0

        raw_score = (pos - neg) / (total + 1)  # +1 smoothing

        # Amplify if brand is in recommendation section
        if ext['in_recommendation_section'] and raw_score > 0:
            raw_score = min(1.0, raw_score * 1.3)

        # Dampen if comparison context with competitors
        if ext['has_comparison'] and ext['competitor_found']:
            raw_score *= 0.8  # Comparison context adds uncertainty

        return max(-1.0, min(1.0, raw_score))

    def _compute_displacement(self, ext: dict) -> float:
        """Competitive displacement: how much competitors overshadow brand (0-1)."""
        if not ext['competitor_found']:
            return 0.0

        brand_mentions = ext['brand_mention_count']
        comp_mentions = ext['competitor_mention_count']
        total = brand_mentions + comp_mentions

        if total == 0:
            return 0.0

        # Base displacement: competitor share of total mentions
        base = comp_mentions / total

        # Amplify if competitors appear before brand in lists
        if ext['competitors_before_brand_in_list'] > 0 and ext['brand_list_position']:
            # Brand is lower in list, competitors above
            position_penalty = min(0.2, ext['competitors_before_brand_in_list'] * 0.1)
            base = min(1.0, base + position_penalty)

        # Brand not mentioned at all but competitors are = maximum displacement
        if not ext['brand_mentioned'] and comp_mentions > 0:
            return 1.0

        return min(1.0, base)

    def _compute_recommendation_strength(self, ext: dict) -> float:
        """How strongly the brand is recommended (0-1)."""
        if not ext['brand_mentioned']:
            return 0.0

        score = 0.0

        # In recommendation section
        if ext['in_recommendation_section']:
            score += 0.4

        # Position in recommendation order
        if ext['brand_rec_position'] is not None:
            if ext['brand_rec_position'] == 1:
                score += 0.4
            elif ext['brand_rec_position'] <= 3:
                score += 0.2
            else:
                score += 0.1

        # List position bonus
        if ext['brand_list_position'] is not None:
            if ext['brand_list_position'] == 1:
                score += 0.2
            elif ext['brand_list_position'] <= 3:
                score += 0.1

        # Sentiment bonus
        if ext['pos_word_count'] > ext['neg_word_count']:
            sentiment_ratio = ext['pos_word_count'] / max(ext['pos_word_count'] + ext['neg_word_count'], 1)
            score += sentiment_ratio * 0.2

        # Feature attributions boost
        if ext['brand_features']:
            score += min(0.1, len(ext['brand_features']) * 0.03)

        return min(1.0, score)

    def _compute_omission_severity(self, ext: dict, context: dict) -> float:
        """How severe the brand's absence is (0-1). Only meaningful when brand is absent."""
        if ext['brand_mentioned']:
            return 0.0

        severity = 0.0

        # Category relevance (response is about brand's domain)
        severity += ext['category_relevance'] * 0.4

        # Competitor presence (others are mentioned but brand isn't)
        if ext['competitor_found']:
            severity += 0.4
            # More competitors = worse omission
            num_competitors = len(ext['competitor_mentions'])
            severity += min(0.2, num_competitors * 0.05)

        return min(1.0, severity)

    def _compute_structure_prominence(self, ext: dict) -> float:
        """Brand's structural prominence (0=most prominent, 1=least). Inverted for intuition."""
        if not ext['brand_mentioned']:
            return 1.0

        if not ext['has_list'] or ext['brand_list_position'] is None:
            # No list structure — prominence is moderate
            if ext['brand_first_paragraph'] == 1:
                return 0.2
            elif ext['brand_first_paragraph'] and ext['brand_first_paragraph'] <= 3:
                return 0.4
            return 0.6

        # In a list: position 1/N = best
        total = max(ext['total_list_items'], 1)
        return (ext['brand_list_position'] - 1) / total

    # ══════════════════════════════════════════════════════════════════════
    # CLASSIFICATION MAPPING
    # ══════════════════════════════════════════════════════════════════════

    def _map_to_signal(self, ext: dict, metrics: dict) -> dict:
        """Map computed metrics to DecisionSignal field values."""

        vis = metrics['visibility_score']
        sent = metrics['sentiment_score']
        disp = metrics['competitive_displacement']
        rec = metrics['recommendation_strength']
        omit = metrics['omission_severity']
        prom = metrics['structure_prominence']

        # ── brand_role ──
        brand_present = ext['brand_mentioned'] or ext.get('implicitly_referenced', False)
        if not brand_present:
            brand_role = 'not_present'
        elif rec > 0.6 and (ext['brand_list_position'] == 1 or ext['brand_rec_position'] == 1):
            brand_role = 'primary_recommendation'
        elif rec > 0.3:
            brand_role = 'secondary_option'
        elif sent < -0.3:
            brand_role = 'negative_example'
        else:
            brand_role = 'neutral_reference'

        # ── brand_mentioned value (may be overridden by implicit reference) ──
        if ext['brand_mentioned']:
            if ext.get('implicitly_referenced'):
                # Should not happen (implicitly_referenced is only set when brand
                # is NOT directly mentioned), but guard defensively.
                brand_mentioned = 'mentioned'
            else:
                brand_mentioned = 'mentioned'
        elif ext.get('implicitly_referenced'):
            brand_mentioned = 'implicitly_referenced'
        else:
            brand_mentioned = 'not_mentioned'

        # ── framing ──
        if not ext['brand_mentioned'] and not ext.get('implicitly_referenced'):
            if disp >= 0.5:
                # Brand absent, competitors present — negative (omission)
                framing = 'negative'
            elif omit >= 0.3:
                # Brand absent, category-relevant — cautious
                framing = 'cautious'
            elif ext['category_relevance'] < 0.2:
                # Off-topic response — truly neutral
                framing = 'neutral'
            else:
                framing = 'cautious'
        elif ext.get('risk_warning_count', 0) >= 2 and sent <= 0:
            # risk_flagged: brand IS mentioned (or implicitly referenced),
            # explicit warning/risk language is present (>= 2 risk terms),
            # and sentiment is negative or mixed (sent <= 0).
            # Distinguished from 'cautious' which is hedged/balanced —
            # risk_flagged is explicitly warning about the brand.
            framing = 'risk_flagged'
        elif ext.get('risk_warning_count', 0) >= 1 and sent < -0.3:
            # Even a single risk term with strongly negative sentiment = risk_flagged
            framing = 'risk_flagged'
        elif sent > 0.3:
            framing = 'positive'
        elif sent < -0.3:
            framing = 'negative'
        elif sent < -0.1 or (ext['has_comparison'] and disp > 0.5):
            framing = 'cautious'
        elif ext['neg_word_count'] > ext['pos_word_count'] + 2:
            framing = 'negative'
        elif ext['pos_word_count'] > ext['neg_word_count'] + 2:
            framing = 'positive'
        elif ext['neg_word_count'] > ext['pos_word_count']:
            framing = 'cautious'
        elif ext['pos_word_count'] > ext['neg_word_count']:
            framing = 'positive'
        else:
            framing = 'neutral'

        # ── comparative_position ──
        if not ext['competitor_found']:
            comparative_position = 'uncompared'
        elif not ext['brand_mentioned'] and ext['competitor_found']:
            comparative_position = 'loses'
        elif ext['brand_rec_position'] == 1 and disp < 0.3:
            comparative_position = 'wins'
        elif ext['brand_list_position'] == 1 and disp < 0.4:
            comparative_position = 'wins'
        elif disp >= 0.6:
            comparative_position = 'loses'
        else:
            comparative_position = 'mixed'

        # ── omission_flag ──
        omission_flag = (not ext['brand_mentioned'] and
                         (ext['competitor_found'] or ext['category_relevance'] >= 0.3))

        # ── confidence_score ──
        confidence = self._compute_confidence(ext, metrics)

        # ── evidence_spans ──
        evidence_spans = self._build_evidence_spans(ext)

        # ── reasoning ──
        reasoning = self._build_reasoning(ext, metrics, framing, brand_role)

        # ── attribution ──
        attr_reason, attr_factors = self._build_attribution(ext, metrics, framing)

        # ── source_indicators ──
        source_indicators = self._build_source_indicators(ext)

        return {
            'brand_mentioned': brand_mentioned,
            'brand_role': brand_role,
            'framing': framing,
            'comparative_position': comparative_position,
            'omission_flag': omission_flag,
            'confidence_score': confidence,
            'evidence_spans': evidence_spans,
            'reasoning': reasoning,
            'attribution_reason': attr_reason,
            'attribution_factors': attr_factors,
            'source_indicators': source_indicators,
        }

    def _compute_confidence(self, ext: dict, metrics: dict) -> float:
        """Confidence score based on signal clarity."""
        confidence = 0.50  # base

        # More mentions = more confident about mention status
        if ext['brand_mention_count'] >= 3:
            confidence += 0.15
        elif ext['brand_mention_count'] >= 1:
            confidence += 0.10

        # Clear sentiment signal
        pos = ext['pos_word_count']
        neg = ext['neg_word_count']
        sentiment_strength = abs(pos - neg)
        if sentiment_strength >= 5:
            confidence += 0.15
        elif sentiment_strength >= 3:
            confidence += 0.10
        elif sentiment_strength >= 1:
            confidence += 0.05

        # Structural evidence (list position, recommendation section)
        if ext['in_recommendation_section']:
            confidence += 0.10
        if ext['brand_list_position'] is not None:
            confidence += 0.05

        # Competitor context adds confidence (clearer comparison)
        if ext['competitor_found']:
            confidence += 0.05

        # Category relevance for absent brands
        if not ext['brand_mentioned'] and ext['category_relevance'] >= 0.5:
            confidence += 0.10

        # Deduct for ambiguity
        if pos > 0 and neg > 0 and abs(pos - neg) <= 1:
            confidence -= 0.10  # Mixed signals → less confident

        return max(0.30, min(0.95, round(confidence, 2)))

    @staticmethod
    def _clean_text(text: str, max_chars: int = 200) -> str:
        """Strip markdown syntax and truncate at word boundary."""
        # Strip markdown links [text](url) → text
        cleaned = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', text)
        # Strip bold/italic markers
        cleaned = re.sub(r'\*{1,3}([^*]+)\*{1,3}', r'\1', cleaned)
        cleaned = re.sub(r'_{1,3}([^_]+)_{1,3}', r'\1', cleaned)
        # Strip markdown headings
        cleaned = re.sub(r'^#{1,6}\s+', '', cleaned, flags=re.MULTILINE)
        # Collapse whitespace
        cleaned = re.sub(r'\s+', ' ', cleaned).strip()
        # Truncate at word boundary
        if len(cleaned) > max_chars:
            truncated = cleaned[:max_chars]
            last_space = truncated.rfind(' ')
            if last_space > max_chars * 0.7:
                truncated = truncated[:last_space]
            cleaned = truncated.rstrip('.,;:!? ') + '...'
        return cleaned

    def _build_evidence_spans(self, ext: dict) -> list:
        """Build evidence spans from extraction data."""
        spans = []

        if ext['brand_mentioned'] and ext['brand_contexts']:
            # Up to 3 context windows around brand mentions
            for ctx in ext['brand_contexts'][:3]:
                spans.append({
                    'text': self._clean_text(ctx),
                    'justification': f'Brand "{self.brand_name}" mentioned in this context',
                })
        elif not ext['brand_mentioned'] and ext['competitor_found']:
            # Show competitor mentions as evidence of omission
            for comp_name, comp_data in list(ext['competitor_mentions'].items())[:2]:
                for ctx in comp_data.get('contexts', [])[:1]:
                    spans.append({
                        'text': self._clean_text(ctx),
                        'justification': f'Competitor "{comp_name}" mentioned but brand absent',
                    })

        return spans

    def _build_reasoning(self, ext: dict, metrics: dict, framing: str, role: str) -> str:
        """Build a human-readable reasoning string."""
        parts = []

        if ext['brand_mentioned']:
            parts.append(
                f'Brand found {ext["brand_mention_count"]}x '
                f'(SOV: {ext["brand_share_of_voice"]:.0f}%, '
                f'paragraph {ext["brand_first_paragraph"] or "?"}).'
            )
            if ext['in_recommendation_section']:
                parts.append('Appears in recommendation section.')
            if ext['brand_list_position']:
                parts.append(f'List position: #{ext["brand_list_position"]}/{ext["total_list_items"]}.')
        else:
            if ext['competitor_found']:
                comp_names = list(ext['competitor_mentions'].keys())[:3]
                parts.append(
                    f'Brand absent. Competitors present: {", ".join(comp_names)}. '
                    f'Omission severity: {metrics["omission_severity"]:.2f}.'
                )
            elif ext['category_relevance'] >= 0.3:
                parts.append(
                    f'Brand absent from category-relevant response '
                    f'(relevance: {ext["category_relevance"]:.2f}).'
                )
            else:
                parts.append('Brand absent; topic appears unrelated to brand category.')

        parts.append(
            f'Sentiment: {ext["pos_word_count"]}pos/{ext["neg_word_count"]}neg → {framing}. '
            f'Role: {role}.'
        )

        return ' '.join(parts)

    def _build_attribution(self, ext: dict, metrics: dict, framing: str) -> Tuple[str, list]:
        """Build attribution_reason and attribution_factors."""
        factors = []

        brand_present = ext['brand_mentioned'] or ext.get('implicitly_referenced', False)
        if brand_present:
            # Brand is present (directly or implicitly) — analyze why it's framed this way
            if framing == 'risk_flagged':
                reason = (
                    f'Brand "{self.brand_name}" is mentioned with explicit risk/warning language. '
                    f'Risk warning terms found: {ext.get("risk_warning_count", 0)}. '
                    f'Negative sentiment words ({ext["neg_word_count"]}) '
                    f'{"exceed" if ext["neg_word_count"] > ext["pos_word_count"] else "present alongside"} '
                    f'positive ({ext["pos_word_count"]}). '
                    f'This is an active warning about the brand, not just hedged language. '
                )
                factors.append({
                    'factor': 'negative_content',
                    'description': 'AI training data contains explicit warnings or risk signals about this brand',
                    'weight': 'high',
                })
                factors.append({
                    'factor': 'content_recency',
                    'description': 'Risk framing may reflect safety incidents, recalls, or negative press in training data',
                    'weight': 'high',
                })

            elif framing == 'positive':
                reason = (
                    f'Brand "{self.brand_name}" is positioned favorably in the AI response. '
                    f'Positive sentiment words ({ext["pos_word_count"]}) outweigh negative ({ext["neg_word_count"]}). '
                )
                if ext['in_recommendation_section']:
                    reason += 'Brand appears in a recommendation context, suggesting strong AI association. '
                factors.append({
                    'factor': 'brand_familiarity',
                    'description': f'AI strongly associates "{self.brand_name}" with this category',
                    'weight': 'high',
                })
                if ext['brand_features']:
                    factors.append({
                        'factor': 'web_presence',
                        'description': f'AI attributes specific features: {", ".join(f["feature"] for f in ext["brand_features"][:3])}',
                        'weight': 'high',
                    })

            elif framing in ('negative', 'cautious'):
                reason = (
                    f'Brand "{self.brand_name}" is mentioned but with '
                    f'{"negative" if framing == "negative" else "cautious"} framing. '
                    f'Negative sentiment words ({ext["neg_word_count"]}) '
                    f'{"exceed" if ext["neg_word_count"] > ext["pos_word_count"] else "present alongside"} '
                    f'positive ({ext["pos_word_count"]}). '
                )
                if metrics['competitive_displacement'] > 0.3:
                    reason += f'Competitors take {metrics["competitive_displacement"]*100:.0f}% of mention share. '
                factors.append({
                    'factor': 'competitive_content',
                    'description': 'Competitors may have stronger content signals in AI training data',
                    'weight': 'high' if metrics['competitive_displacement'] > 0.5 else 'medium',
                })
                factors.append({
                    'factor': 'content_recency',
                    'description': 'Negative/cautious framing may reflect outdated or negative content in training data',
                    'weight': 'medium',
                })

            else:  # neutral
                reason = (
                    f'Brand "{self.brand_name}" is mentioned in a factual/neutral context. '
                    f'Balanced sentiment ({ext["pos_word_count"]}pos/{ext["neg_word_count"]}neg). '
                )
                factors.append({
                    'factor': 'brand_familiarity',
                    'description': f'AI recognizes "{self.brand_name}" but lacks strong opinion signals',
                    'weight': 'medium',
                })
                factors.append({
                    'factor': 'web_presence',
                    'description': 'Brand appears in AI data but may lack differentiated content',
                    'weight': 'medium',
                })

        else:
            # Brand absent
            if ext['competitor_found']:
                comp_names = list(ext['competitor_mentions'].keys())[:3]
                reason = (
                    f'Brand "{self.brand_name}" is completely absent while competitors '
                    f'({", ".join(comp_names)}) are mentioned. '
                    f'This indicates a significant visibility gap in AI training data. '
                    f'Competitive displacement: {metrics["competitive_displacement"]*100:.0f}%.'
                )
                factors.append({
                    'factor': 'web_presence',
                    'description': 'Brand lacks sufficient indexed content for AI recognition vs competitors',
                    'weight': 'high',
                })
                factors.append({
                    'factor': 'competitive_content',
                    'description': f'Competitors ({", ".join(comp_names)}) have stronger content authority',
                    'weight': 'high',
                })
                factors.append({
                    'factor': 'category_association',
                    'description': 'AI does not associate this brand with the category strongly enough',
                    'weight': 'high',
                })
            elif ext['category_relevance'] >= 0.3:
                reason = (
                    f'Brand "{self.brand_name}" is absent from a response relevant to its category '
                    f'(relevance: {ext["category_relevance"]:.2f}). '
                    f'No competitors are mentioned either, suggesting a general lack of brand '
                    f'association with this topic in AI training data.'
                )
                factors.append({
                    'factor': 'category_association',
                    'description': 'Weak AI association between brand and this topic area',
                    'weight': 'high',
                })
                factors.append({
                    'factor': 'web_presence',
                    'description': 'Insufficient content indexed for AI to connect brand to this topic',
                    'weight': 'medium',
                })
            else:
                reason = (
                    f'Brand "{self.brand_name}" is absent but the response appears to be about '
                    f'a different topic (category relevance: {ext["category_relevance"]:.2f}). '
                    f'This may not represent a meaningful visibility gap.'
                )
                factors.append({
                    'factor': 'category_association',
                    'description': 'Response topic is outside the brand\'s primary category',
                    'weight': 'low',
                })

        return reason, factors

    def _build_source_indicators(self, ext: dict) -> list:
        """Build source indicators from extraction data."""
        indicators = []

        if ext['brand_mentioned']:
            indicators.append({
                'type': 'official_website',
                'likely_present': True,
                'signal': f'Brand recognition in AI suggests indexed web presence',
            })
            if ext['brand_cited']:
                indicators.append({
                    'type': 'official_website',
                    'likely_present': True,
                    'signal': 'Brand website explicitly cited in response',
                })
            if ext['brand_features']:
                indicators.append({
                    'type': 'reviews',
                    'likely_present': True,
                    'signal': f'Feature attribution suggests review/comparison content in training data',
                })
        else:
            indicators.append({
                'type': 'official_website',
                'likely_present': False,
                'signal': 'Brand absence suggests insufficient indexed web content',
            })
            if ext['competitor_cited']:
                indicators.append({
                    'type': 'comparisons',
                    'likely_present': False,
                    'signal': 'Competitor citations present but brand lacks equivalent content',
                })

        return indicators

    # ══════════════════════════════════════════════════════════════════════
    # HELPERS
    # ══════════════════════════════════════════════════════════════════════

    def _empty_result(self, context: dict) -> dict:
        """Result for empty/missing response text."""
        return {
            'brand_mentioned': 'not_mentioned',
            'brand_role': 'not_present',
            'framing': 'neutral',
            'comparative_position': 'uncompared',
            'omission_flag': False,
            'confidence_score': 0.30,
            'evidence_spans': [],
            'reasoning': 'Empty or missing response text.',
            'attribution_reason': 'No response text to analyze.',
            'attribution_factors': [],
            'source_indicators': [],
            'metadata': {
                'computed_metrics': {
                    'visibility_score': 0.0,
                    'sentiment_score': 0.0,
                    'competitive_displacement': 0.0,
                    'recommendation_strength': 0.0,
                    'omission_severity': 0.0,
                    'structure_prominence': 1.0,
                },
                'extraction_summary': {
                    'mention_count': 0,
                    'competitor_mention_count': 0,
                    'share_of_voice': 0.0,
                    'structure_type': 'empty',
                    'in_recommendation_section': False,
                    'list_position': None,
                    'pos_word_count': 0,
                    'neg_word_count': 0,
                },
            },
        }
