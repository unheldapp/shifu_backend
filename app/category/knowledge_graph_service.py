"""
Knowledge Graph Service — The RELATIONSHIP Layer

Extracts and analyzes entity relationships from AI responses to build
a knowledge graph showing WHY brands are connected in AI's understanding.

Entities tracked:
- Brand ↔ Ingredient (e.g., "CeraVe" ← "ceramides")
- Brand ↔ Problem (e.g., "CeraVe" ← "dry skin")
- Brand ↔ Feature (e.g., "CeraVe" ← "fragrance-free")
- Brand ↔ Adjective (e.g., "CeraVe" ← "affordable")
- Brand ↔ Authority (e.g., "CeraVe" ← "dermatologist recommended")
- Problem ↔ Ingredient (e.g., "dry skin" ← "ceramides")

Core capabilities:
1. LLM-structured entity extraction
2. Deterministic pattern matching for common entities
3. Graph construction and weighting
4. Centrality computation
5. Gap analysis between brands

Author: AI Brand Intelligence Team
"""

import logging
import re
import json
from collections import defaultdict, Counter
from typing import Dict, List, Tuple, Optional, Any
from decimal import Decimal

# Import fuzzywuzzy for fuzzy string matching (install with: pip install fuzzywuzzy)
try:
    from fuzzywuzzy import fuzz
    HAS_FUZZYWUZZY = True
except ImportError:
    logger.warning("fuzzywuzzy not available. Install with: pip install fuzzywuzzy python-Levenshtein")
    HAS_FUZZYWUZZY = False

from django.db.models import Count, Q, Sum, F
from django.utils import timezone

from app.category.models import (
    CategoryScan,
    CategoryScanExecution,
    CategoryBrandMention,
    CategoryBrandIndex,
)
from app.intelligence.models import KnowledgeGraphEdge
from app.category.providers import ProviderRegistry

logger = logging.getLogger(__name__)


# =============================================================================
# Entity Pattern Dictionaries
# =============================================================================

INGREDIENT_PATTERNS = [
    # Skincare
    r'\b(retinol|niacinamide|ceramides?|hyaluronic acid|vitamin [ABCDE])\b',
    r'\b(salicylic acid|glycolic acid|lactic acid|peptides?|collagen)\b',
    r'\b(alpha hydroxy acid|beta hydroxy acid|AHA|BHA)\b',
    r'\b(benzoyl peroxide|tea tree oil|aloe vera|caffeine)\b',

    # General
    r'\b(parabens?|sulfates?|fragrance|alcohol)\b',
]

PROBLEM_PATTERNS = [
    # Skin
    r'\b(dry skin|oily skin|combination skin|sensitive skin|acne-prone)\b',
    r'\b(acne|pimples|blackheads|whiteheads|clogged pores)\b',
    r'\b(wrinkles|fine lines|aging skin|dark spots|hyperpigmentation)\b',
    r'\b(redness|irritation|inflammation|rosacea|eczema)\b',
    r'\b(dullness|uneven tone|texture|large pores)\b',
]

ADJECTIVE_PATTERNS = [
    # Quality
    r'\b(effective|powerful|gentle|mild|strong|lightweight|rich|thick)\b',
    r'\b(fast-acting|slow-release|long-lasting|quick)\b',

    # Price
    r'\b(affordable|budget|expensive|premium|luxury|drugstore)\b',
    r'\b(value|cost-effective|cheap|pricey)\b',

    # Authority
    r'\b(clinical|dermatologist|medical|pharmaceutical|professional)\b',
    r'\b(natural|organic|clean|vegan|cruelty-free)\b',
    r'\b(tested|approved|recommended|trusted|reliable)\b',
]

AUTHORITY_PATTERNS = [
    r'\b(dermatologist[- ]recommended|doctor[- ]recommended)\b',
    r'\b(clinically tested|clinically proven|FDA[- ]approved)\b',
    r'\b(award[- ]winning|bestseller|top[- ]rated)\b',
    r'\b(expert[- ]recommended|professional[- ]grade)\b',
]


class KnowledgeGraphService:
    """
    Service for building and analyzing category-level knowledge graphs.

    Combines deterministic pattern matching with LLM-structured extraction
    to build a comprehensive graph of entity relationships.
    """

    def __init__(self):
        self.provider_registry = ProviderRegistry()
        
        # Entity normalization cache
        self._normalization_cache = {}
        
        # Common entity variations for normalization
        self.ENTITY_VARIATIONS = {
            'retinol': ['retinol', 'retinol serum', 'retinoid', 'vitamin a', 'retinyl palmitate'],
            'niacinamide': ['niacinamide', 'nicotinamide', 'vitamin b3', 'niacin'],
            'hyaluronic acid': ['hyaluronic acid', 'hyaluronate', 'sodium hyaluronate', 'ha'],
            'ceramides': ['ceramide', 'ceramides', 'ceramide complex'],
            'salicylic acid': ['salicylic acid', 'bha', 'beta hydroxy acid'],
            'glycolic acid': ['glycolic acid', 'aha', 'alpha hydroxy acid'],
            'vitamin c': ['vitamin c', 'ascorbic acid', 'l-ascorbic acid', 'magnesium ascorbyl phosphate'],
            'dry skin': ['dry skin', 'dehydrated skin', 'lack of moisture'],
            'oily skin': ['oily skin', 'greasy skin', 'excess oil'],
            'acne': ['acne', 'pimples', 'breakouts', 'blemishes'],
            'sensitive skin': ['sensitive skin', 'irritated skin', 'reactive skin'],
        }

    # =========================================================================
    # 1. Entity Normalization and Deduplication 
    # =========================================================================

    def _normalize_entity(self, entity: str, entity_type: str = None) -> str:
        """
        Normalize entity names for deduplication.
        
        Handles:
        - Case normalization (lowercases)
        - Whitespace stripping
        - Common variations mapping
        - Fuzzy matching for near-duplicates
        
        Args:
            entity: The entity name to normalize
            entity_type: Optional type hint for better normalization
            
        Returns:
            Canonical normalized entity name
        """
        if not entity or not isinstance(entity, str):
            return ''
            
        # Check cache first
        cache_key = f"{entity}:{entity_type or 'unknown'}"
        if cache_key in self._normalization_cache:
            return self._normalization_cache[cache_key]
            
        # Basic normalization
        normalized = entity.lower().strip()
        
        # Remove extra whitespace
        normalized = ' '.join(normalized.split())
        
        # Remove common suffixes that don't change meaning
        suffixes_to_remove = [' product', ' formula', ' treatment', ' solution', ' complex']
        for suffix in suffixes_to_remove:
            if normalized.endswith(suffix):
                normalized = normalized[:-len(suffix)].strip()
                
        # Handle known variations
        for canonical, variations in self.ENTITY_VARIATIONS.items():
            if normalized in [v.lower() for v in variations]:
                normalized = canonical
                break
                
        # Fuzzy matching for near-duplicates (only if no exact match found and fuzzywuzzy available)
        if HAS_FUZZYWUZZY and normalized not in [canonical.lower() for canonical in self.ENTITY_VARIATIONS.keys()]:
            best_match = None
            best_score = 0
            
            for canonical in self.ENTITY_VARIATIONS.keys():
                score = fuzz.ratio(normalized, canonical.lower())
                if score >= 85 and score > best_score:  # 85% similarity threshold
                    best_match = canonical
                    best_score = score
                    
            if best_match:
                normalized = best_match
        elif not HAS_FUZZYWUZZY:
            # Fallback: simple string containment check
            for canonical, variations in self.ENTITY_VARIATIONS.items():
                canonical_lower = canonical.lower()
                if (canonical_lower in normalized or normalized in canonical_lower) and abs(len(canonical_lower) - len(normalized)) <= 3:
                    normalized = canonical
                    break
                
        # Cache the result
        self._normalization_cache[cache_key] = normalized
        
        return normalized

    def _deduplicate_relationships(
        self, 
        relationships: Dict[str, List[Tuple[str, str]]]
    ) -> Dict[str, List[Tuple[str, str]]]:
        """
        Deduplicate relationships using entity normalization.
        
        Args:
            relationships: Dict of relationship_type -> [(source, target), ...]
            
        Returns:
            Deduplicated relationships with normalized entities
        """
        deduplicated = {}
        
        for rel_type, pairs in relationships.items():
            normalized_pairs = set()
            
            for source, target in pairs:
                # Normalize both entities
                if rel_type.startswith('brand_'):
                    # Brand is always the source
                    norm_source = source.strip()  # Keep brand names as-is 
                    norm_target = self._normalize_entity(target, rel_type.split('_')[1])
                elif rel_type == 'problem_ingredient':
                    norm_source = self._normalize_entity(source, 'problem')
                    norm_target = self._normalize_entity(target, 'ingredient')
                else:
                    norm_source = self._normalize_entity(source)
                    norm_target = self._normalize_entity(target)
                    
                if norm_source and norm_target:
                    normalized_pairs.add((norm_source, norm_target))
                    
            deduplicated[rel_type] = list(normalized_pairs)
            
        return deduplicated

    # =========================================================================
    # 2. Confidence Scoring
    # =========================================================================

    def _calculate_confidence_score(
        self, 
        extraction_method: str,
        context_strength: str = 'medium'
    ) -> float:
        """
        Calculate confidence score for extracted relationships.
        
        Args:
            extraction_method: 'regex', 'llm', or 'both'
            context_strength: 'weak', 'medium', 'strong'
            
        Returns:
            Confidence score between 0.0 and 1.0
        """
        base_scores = {
            'regex': 0.6,
            'llm': 0.8,
            'both': 0.95,
        }
        
        context_modifiers = {
            'weak': 0.8,
            'medium': 1.0,
            'strong': 1.1,
        }
        
        base_score = base_scores.get(extraction_method, 0.5)
        context_modifier = context_modifiers.get(context_strength, 1.0)
        
        confidence = base_score * context_modifier
        
        # Ensure it's within bounds
        return min(1.0, max(0.0, confidence))

    # =========================================================================
    # 3. Entity Extraction
    # =========================================================================

    def extract_entities_deterministic(
        self,
        response_text: str,
        brand_names: List[str]
    ) -> Dict[str, Any]:
        """
        Extract entities using deterministic pattern matching.

        Returns dict with relationships and confidence scores:
        {
            'relationships': dict of entity_type -> [(brand, entity), ...],
            'confidence_scores': dict of relationship -> confidence_score,
            'extraction_method': 'regex'
        }
        """
        if not response_text:
            return {
                'relationships': {},
                'confidence_scores': {},
                'extraction_method': 'regex'
            }

        text_lower = response_text.lower()
        relationships = defaultdict(list)
        confidence_scores = {}

        # Find ingredients
        for pattern in INGREDIENT_PATTERNS:
            for match in re.finditer(pattern, text_lower):
                ingredient = match.group(1)
                # Link to brands mentioned in same sentence
                for brand in brand_names:
                    if self._in_same_context(text_lower, brand.lower(), ingredient):
                        relationships['brand_ingredient'].append((brand, ingredient))

        # Find problems
        for pattern in PROBLEM_PATTERNS:
            for match in re.finditer(pattern, text_lower):
                problem = match.group(1)
                for brand in brand_names:
                    if self._in_same_context(text_lower, brand.lower(), problem):
                        relationships['brand_problem'].append((brand, problem))

        # Find adjectives
        for pattern in ADJECTIVE_PATTERNS:
            for match in re.finditer(pattern, text_lower):
                adjective = match.group(1)
                for brand in brand_names:
                    if self._in_same_context(text_lower, brand.lower(), adjective):
                        relationships['brand_adjective'].append((brand, adjective))

        # Find authority signals
        for pattern in AUTHORITY_PATTERNS:
            for match in re.finditer(pattern, text_lower):
                authority = match.group(0)
                for brand in brand_names:
                    if self._in_same_context(text_lower, brand.lower(), authority):
                        relationships['brand_authority'].append((brand, authority))

        # Deduplicate using normalization
        relationships = self._deduplicate_relationships(dict(relationships))
        
        # Calculate confidence scores for each relationship
        for rel_type, pairs in relationships.items():
            for source, target in pairs:
                confidence = self._calculate_confidence_score('regex', 'medium')
                confidence_scores[f"{source}-{rel_type}-{target}"] = confidence

        return {
            'relationships': relationships,
            'confidence_scores': confidence_scores,
            'extraction_method': 'regex'
        }

    def extract_entities_llm(
        self,
        response_text: str,
        brand_names: List[str],
        model: str = 'gpt-4o-mini'
    ) -> Dict[str, Any]:
        """
        Extract entities using LLM structured output with robust JSON parsing.

        More accurate than pattern matching but slower and costs tokens.
        Returns dict with relationships, confidence scores, and extraction method.
        """
        if not response_text or not brand_names:
            return {
                'relationships': {},
                'confidence_scores': {},
                'extraction_method': 'llm'
            }

        # Build extraction prompt
        prompt = f"""Extract entity relationships from this AI response about brands.

Response:
{response_text[:2000]}

Brands mentioned: {', '.join(brand_names)}

Return JSON with these exact keys:
{{
  "brand_ingredient": [{{"brand": "BrandName", "ingredient": "ingredient name"}}],
  "brand_problem": [{{"brand": "BrandName", "problem": "problem solved"}}],
  "brand_adjective": [{{"brand": "BrandName", "adjective": "descriptive word"}}],
  "brand_authority": [{{"brand": "BrandName", "authority": "trust signal"}}],
  "problem_ingredient": [{{"problem": "problem name", "ingredient": "ingredient that solves it"}}]
}}

Only include relationships explicitly stated in the text. Keep entity names short (2-4 words max).
"""

        try:
            provider = self.provider_registry.get_provider(model)
            if not provider:
                logger.warning(f"No provider for {model}, falling back to deterministic")
                return self.extract_entities_deterministic(response_text, brand_names)

            # Use JSON mode if available
            resp = provider.execute(
                prompt=prompt,
                temperature=0.1,
                max_tokens=1000,
            )

            # Robust JSON parsing with multiple strategies
            data = self._parse_json_response(resp.text)
            if not data:
                logger.warning("Failed to parse LLM JSON response, falling back to deterministic")
                return self.extract_entities_deterministic(response_text, brand_names)

            # Convert to tuples
            relationships = {}
            for rel_type in ['brand_ingredient', 'brand_problem', 'brand_adjective', 'brand_authority']:
                if rel_type in data and isinstance(data[rel_type], list):
                    relationships[rel_type] = [
                        (item['brand'], item.get('ingredient') or item.get('problem') or item.get('adjective') or item.get('authority'))
                        for item in data[rel_type]
                        if isinstance(item, dict) and 'brand' in item and (
                            item.get('ingredient') or item.get('problem') or 
                            item.get('adjective') or item.get('authority')
                        )
                    ]

            # Problem-ingredient edges
            if 'problem_ingredient' in data and isinstance(data['problem_ingredient'], list):
                relationships['problem_ingredient'] = [
                    (item['problem'], item['ingredient'])
                    for item in data['problem_ingredient']
                    if isinstance(item, dict) and 'problem' in item and 'ingredient' in item
                ]

            # Deduplicate using normalization
            relationships = self._deduplicate_relationships(relationships)
            
            # Calculate confidence scores
            confidence_scores = {}
            for rel_type, pairs in relationships.items():
                for source, target in pairs:
                    confidence = self._calculate_confidence_score('llm', 'strong')
                    confidence_scores[f"{source}-{rel_type}-{target}"] = confidence

            return {
                'relationships': relationships,
                'confidence_scores': confidence_scores,
                'extraction_method': 'llm'
            }

        except Exception as exc:
            logger.error(f"LLM entity extraction failed: {exc}")
            # Fallback to deterministic extraction
            return self.extract_entities_deterministic(response_text, brand_names)

    def _parse_json_response(self, response_text: str) -> Optional[Dict]:
        """
        Robust JSON parsing with multiple strategies for malformed responses.
        
        Tries:
        1. Direct JSON parsing
        2. Extract from markdown code blocks
        3. Regex extraction of JSON objects
        4. Fix common JSON issues and retry
        
        Args:
            response_text: Raw LLM response text
            
        Returns:
            Parsed JSON dict or None if all strategies fail
        """
        if not response_text:
            return None
            
        # Strategy 1: Direct parsing
        try:
            return json.loads(response_text.strip())
        except json.JSONDecodeError:
            pass
            
        # Strategy 2: Extract from markdown code blocks
        code_block_patterns = [
            r'```json\s*(\{.+?\})\s*```',
            r'```\s*(\{.+?\})\s*```',
            r'`(\{.+?\})`',
        ]
        
        for pattern in code_block_patterns:
            match = re.search(pattern, response_text, re.DOTALL | re.IGNORECASE)
            if match:
                try:
                    return json.loads(match.group(1))
                except json.JSONDecodeError:
                    continue
                    
        # Strategy 3: Regex extraction of JSON-like objects
        json_pattern = r'\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}'
        matches = re.findall(json_pattern, response_text, re.DOTALL)
        
        for match in matches:
            try:
                return json.loads(match)
            except json.JSONDecodeError:
                continue
                
        # Strategy 4: Fix common JSON issues and retry
        cleaned_text = response_text.strip()
        
        # Fix trailing commas
        cleaned_text = re.sub(r',(\s*[\]}])', r'\1', cleaned_text)
        
        # Fix single quotes to double quotes
        cleaned_text = re.sub(r"'([^']*)':", r'"\1":', cleaned_text)
        cleaned_text = re.sub(r":\s*'([^']*)'", r': "\1"', cleaned_text)
        
        # Try parsing cleaned text
        try:
            return json.loads(cleaned_text)
        except json.JSONDecodeError:
            pass
            
        # Strategy 5: Extract just the JSON object part
        start_brace = cleaned_text.find('{')
        end_brace = cleaned_text.rfind('}')
        
        if start_brace != -1 and end_brace != -1 and start_brace < end_brace:
            json_part = cleaned_text[start_brace:end_brace+1]
            try:
                return json.loads(json_part)
            except json.JSONDecodeError:
                pass
                
        logger.warning(f"All JSON parsing strategies failed for: {response_text[:200]}...")
        return None

    def _in_same_context(self, text: str, term1: str, term2: str, window: int = 100) -> bool:
        """Check if two terms appear within a character window of each other."""
        pos1 = text.find(term1)
        pos2 = text.find(term2)
        if pos1 == -1 or pos2 == -1:
            return False
        return abs(pos1 - pos2) <= window

    # =========================================================================
    # 2. Graph Building
    # =========================================================================

    def build_graph_for_scan(
        self,
        scan: CategoryScan,
        use_llm: bool = False,
        llm_sample_rate: float = 0.2
    ) -> Dict[str, int]:
        """
        Build knowledge graph from all executions in a scan.

        Args:
            scan: CategoryScan to process
            use_llm: Whether to use LLM extraction (more accurate, more expensive)
            llm_sample_rate: If use_llm=True, what % of executions to process (0.0-1.0)

        Returns:
            Stats dict with edge counts
        """
        executions = scan.executions.filter(status='completed').select_related('prompt')
        total = executions.count()

        if total == 0:
            return {'error': 'No completed executions found'}

        logger.info(f"Building knowledge graph for scan {scan.id} ({total} executions)")

        # Get all brand names
        brand_names = list(
            CategoryBrandMention.objects.filter(scan=scan)
            .values_list('brand_name', flat=True)
            .distinct()
        )

        if not brand_names:
            return {'error': 'No brand mentions found'}

        edge_counts = defaultdict(int)
        now = timezone.now()

        for i, execution in enumerate(executions, 1):
            # Deterministic extraction (always run)
            entities_det = self.extract_entities_deterministic(
                execution.response_text or '',
                brand_names
            )

            # LLM extraction (sample)
            entities_llm = {}
            if use_llm and (i / total) <= llm_sample_rate:
                entities_llm = self.extract_entities_llm(
                    execution.response_text or '',
                    brand_names,
                    model=execution.model
                )

            # Merge results (LLM takes precedence for sampled executions)
            if entities_llm and 'relationships' in entities_llm:
                entities_data = entities_llm
            elif 'relationships' in entities_det:
                entities_data = entities_det
            else:
                # Fallback for backward compatibility
                entities_data = {'relationships': entities_det, 'confidence_scores': {}}

            relationships = entities_data.get('relationships', {})
            confidence_scores = entities_data.get('confidence_scores', {})
            extraction_method = entities_data.get('extraction_method', 'unknown')

            # Create edges with confidence scores
            for rel_type, pairs in relationships.items():
                for source, target in pairs:
                    if not source or not target:
                        continue

                    # Get confidence score for this relationship
                    confidence_key = f"{source}-{rel_type}-{target}"
                    confidence = confidence_scores.get(confidence_key, 0.5)

                    # Map relationship type to graph schema
                    if rel_type == 'brand_ingredient':
                        self._upsert_edge_with_confidence(
                            'brand', source, 'has_ingredient', 'ingredient', target,
                            scan, now, confidence, extraction_method
                        )
                        edge_counts['brand_ingredient'] += 1

                    elif rel_type == 'brand_problem':
                        self._upsert_edge_with_confidence(
                            'brand', source, 'solves', 'problem', target,
                            scan, now, confidence, extraction_method
                        )
                        edge_counts['brand_problem'] += 1

                    elif rel_type == 'brand_adjective':
                        self._upsert_edge_with_confidence(
                            'brand', source, 'described_as', 'adjective', target,
                            scan, now, confidence, extraction_method
                        )
                        edge_counts['brand_adjective'] += 1

                    elif rel_type == 'brand_authority':
                        self._upsert_edge_with_confidence(
                            'brand', source, 'endorsed_by', 'authority', target,
                            scan, now, confidence, extraction_method
                        )
                        edge_counts['brand_authority'] += 1

                    elif rel_type == 'problem_ingredient':
                        self._upsert_edge_with_confidence(
                            'problem', source, 'treated_with', 'ingredient', target,
                            scan, now, confidence, extraction_method
                        )
                        edge_counts['problem_ingredient'] += 1

            # Add co-occurrence edges from brand mentions
            mentions = CategoryBrandMention.objects.filter(execution=execution)
            mentioned_brands = [m.brand_name for m in mentions]

            for i, b1 in enumerate(mentioned_brands):
                for b2 in mentioned_brands[i+1:]:
                    self._upsert_edge(
                        'brand', b1, 'co_occurs_with', 'brand', b2,
                        scan, now
                    )
                    edge_counts['brand_brand'] += 1

            if (i % 50 == 0) or (i == total):
                logger.debug(f"  [{i}/{total}] processed")

        stats = {
            'total_executions_processed': total,
            'total_edges_created': sum(edge_counts.values()),
            'edge_breakdown': dict(edge_counts),
            'llm_extraction_used': use_llm,
            'llm_sample_rate': llm_sample_rate if use_llm else 0.0,
        }

        # Store in scan metadata
        metadata = scan.metadata or {}
        metadata['knowledge_graph'] = stats
        scan.metadata = metadata
        scan.save(update_fields=['metadata'])

        logger.info(f"Knowledge graph complete: {stats['total_edges_created']} edges")
        return stats

    def _upsert_edge(
        self,
        source_type: str,
        source_name: str,
        relationship: str,
        target_type: str,
        target_name: str,
        scan: CategoryScan,
        now: timezone
    ):
        """Create or increment a knowledge graph edge."""
        edge, created = KnowledgeGraphEdge.objects.get_or_create(
            source_type=source_type,
            source_name=source_name,
            relationship=relationship,
            target_type=target_type,
            target_name=target_name,
            defaults={
                'weight': 1.0,
                'first_seen': now,
                'last_seen': now,
                'observation_count': 1,
                'sampling_run': None,  # Category-level, not brand-scoped
                'metadata': {'category_scan_id': str(scan.id)},
            },
        )
        if not created:
            KnowledgeGraphEdge.objects.filter(pk=edge.pk).update(
                weight=F('weight') + 1.0,
                observation_count=F('observation_count') + 1,
                last_seen=now,
            )

    def _upsert_edge_with_confidence(
        self,
        source_type: str,
        source_name: str,
        relationship: str,
        target_type: str,
        target_name: str,
        scan: CategoryScan,
        now: timezone,
        confidence: float,
        extraction_method: str
    ):
        """Create or increment a knowledge graph edge with confidence score."""
        edge, created = KnowledgeGraphEdge.objects.get_or_create(
            source_type=source_type,
            source_name=source_name,
            relationship=relationship,
            target_type=target_type,
            target_name=target_name,
            defaults={
                'weight': 1.0,
                'first_seen': now,
                'last_seen': now,
                'observation_count': 1,
                'sampling_run': None,  # Category-level, not brand-scoped
                'metadata': {
                    'category_scan_id': str(scan.id),
                    'confidence_score': confidence,
                    'extraction_method': extraction_method,
                    'confidence_history': [confidence],
                },
            },
        )
        if not created:
            # Update existing edge
            current_metadata = edge.metadata or {}
            confidence_history = current_metadata.get('confidence_history', [])
            confidence_history.append(confidence)
            
            # Calculate weighted average confidence
            avg_confidence = sum(confidence_history) / len(confidence_history)
            
            current_metadata.update({
                'confidence_score': avg_confidence,
                'confidence_history': confidence_history[-10:],  # Keep last 10 observations
                'extraction_method': extraction_method,  # Update to latest method
            })
            
            KnowledgeGraphEdge.objects.filter(pk=edge.pk).update(
                weight=F('weight') + 1.0,
                observation_count=F('observation_count') + 1,
                last_seen=now,
                metadata=current_metadata,
            )

    # =========================================================================
    # 3. Centrality & Analysis
    # =========================================================================

    def compute_node_centrality(
        self,
        scan: CategoryScan,
        node_type: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Compute centrality scores for nodes in the graph.

        Centrality = degree (number of connections)

        Args:
            scan: CategoryScan to analyze
            node_type: Filter by node type (e.g., 'ingredient', 'problem')

        Returns:
            List of nodes with centrality scores, sorted by centrality desc
        """
        # Get all edges for this scan
        edges = KnowledgeGraphEdge.objects.filter(
            metadata__category_scan_id=str(scan.id)
        )

        if node_type:
            edges = edges.filter(
                Q(source_type=node_type) | Q(target_type=node_type)
            )

        # Count connections per node
        node_degrees = defaultdict(lambda: {'in_degree': 0, 'out_degree': 0, 'total_weight': 0.0})

        for edge in edges:
            source_key = f"{edge.source_type}:{edge.source_name}"
            target_key = f"{edge.target_type}:{edge.target_name}"

            node_degrees[source_key]['out_degree'] += 1
            node_degrees[source_key]['total_weight'] += edge.weight

            node_degrees[target_key]['in_degree'] += 1
            node_degrees[target_key]['total_weight'] += edge.weight

        # Build result list
        results = []
        for node_key, stats in node_degrees.items():
            node_type_val, node_name = node_key.split(':', 1)
            centrality = stats['in_degree'] + stats['out_degree']

            results.append({
                'node_type': node_type_val,
                'node_name': node_name,
                'centrality': centrality,
                'in_degree': stats['in_degree'],
                'out_degree': stats['out_degree'],
                'total_weight': round(stats['total_weight'], 1),
            })

        # Sort by centrality descending
        results.sort(key=lambda x: (-x['centrality'], -x['total_weight']))

        return results

    def get_brand_subgraph(
        self,
        scan: CategoryScan,
        brand_name: str
    ) -> Dict[str, Any]:
        """
        Get all edges connected to a specific brand.

        Returns:
            {
                'brand': brand_name,
                'total_edges': int,
                'ingredients': [{'name': str, 'weight': float}, ...],
                'problems': [{'name': str, 'weight': float}, ...],
                'adjectives': [{'name': str, 'weight': float}, ...],
                'authorities': [{'name': str, 'weight': float}, ...],
                'co_occurring_brands': [{'name': str, 'weight': float}, ...],
            }
        """
        edges = KnowledgeGraphEdge.objects.filter(
            metadata__category_scan_id=str(scan.id)
        ).filter(
            Q(source_name__iexact=brand_name) | Q(target_name__iexact=brand_name)
        )

        if not edges.exists():
            return {'error': f'No graph edges found for brand {brand_name}'}

        # Group by relationship type
        ingredients = []
        problems = []
        adjectives = []
        authorities = []
        co_occurring_brands = []

        for edge in edges:
            if edge.source_name.lower() == brand_name.lower():
                # Outgoing edge
                if edge.relationship == 'has_ingredient':
                    ingredients.append({'name': edge.target_name, 'weight': edge.weight})
                elif edge.relationship == 'solves':
                    problems.append({'name': edge.target_name, 'weight': edge.weight})
                elif edge.relationship == 'described_as':
                    adjectives.append({'name': edge.target_name, 'weight': edge.weight})
                elif edge.relationship == 'endorsed_by':
                    authorities.append({'name': edge.target_name, 'weight': edge.weight})
                elif edge.relationship == 'co_occurs_with' and edge.target_type == 'brand':
                    co_occurring_brands.append({'name': edge.target_name, 'weight': edge.weight})

            elif edge.target_name.lower() == brand_name.lower():
                # Incoming edge
                if edge.relationship == 'co_occurs_with' and edge.source_type == 'brand':
                    co_occurring_brands.append({'name': edge.source_name, 'weight': edge.weight})

        # Sort by weight descending
        for lst in [ingredients, problems, adjectives, authorities, co_occurring_brands]:
            lst.sort(key=lambda x: -x['weight'])

        return {
            'brand': brand_name,
            'total_edges': edges.count(),
            'ingredients': ingredients[:20],
            'problems': problems[:20],
            'adjectives': adjectives[:20],
            'authorities': authorities[:10],
            'co_occurring_brands': co_occurring_brands[:15],
        }

    def analyze_graph_gaps(
        self,
        scan: CategoryScan,
        brand: str,
        competitor: str
    ) -> Dict[str, Any]:
        """
        Identify knowledge graph gaps between brand and competitor.

        Returns:
            {
                'brand': brand,
                'competitor': competitor,
                'gaps': {
                    'ingredients': [nodes competitor has that brand doesn't],
                    'problems': [...],
                    'adjectives': [...],
                    'authorities': [...],
                },
                'strengths': {same structure, nodes brand has that competitor doesn't}
            }
        """
        brand_graph = self.get_brand_subgraph(scan, brand)
        comp_graph = self.get_brand_subgraph(scan, competitor)

        if 'error' in brand_graph or 'error' in comp_graph:
            return {'error': 'One or both brands not found in knowledge graph'}

        def get_node_set(graph, key):
            return {item['name'].lower() for item in graph.get(key, [])}

        def get_weighted_list(graph, key):
            return {item['name'].lower(): item['weight'] for item in graph.get(key, [])}

        gaps = {}
        strengths = {}

        for key in ['ingredients', 'problems', 'adjectives', 'authorities']:
            brand_nodes = get_weighted_list(brand_graph, key)
            comp_nodes = get_weighted_list(comp_graph, key)

            # Gaps: nodes competitor has that brand doesn't
            gap_nodes = []
            for node, weight in comp_nodes.items():
                if node not in brand_nodes:
                    gap_nodes.append({
                        'node': node,
                        'competitor_weight': weight,
                        'your_weight': 0,
                        'gap': weight,
                    })
            gap_nodes.sort(key=lambda x: -x['competitor_weight'])
            gaps[key] = gap_nodes[:10]

            # Strengths: nodes brand has that competitor doesn't
            strength_nodes = []
            for node, weight in brand_nodes.items():
                if node not in comp_nodes:
                    strength_nodes.append({
                        'node': node,
                        'your_weight': weight,
                        'competitor_weight': 0,
                        'advantage': weight,
                    })
            strength_nodes.sort(key=lambda x: -x['your_weight'])
            strengths[key] = strength_nodes[:10]

        return {
            'brand': brand,
            'competitor': competitor,
            'gaps': gaps,
            'strengths': strengths,
        }

    # =========================================================================
    # 4. Full Graph Export
    # =========================================================================

    def get_full_graph(
        self,
        scan: CategoryScan,
        limit: int = 500
    ) -> Dict[str, Any]:
        """
        Export full knowledge graph for visualization.

        Returns:
            {
                'nodes': [{'id': str, 'type': str, 'name': str, 'centrality': int}, ...],
                'edges': [{'source': str, 'target': str, 'relationship': str, 'weight': float}, ...],
                'stats': {...}
            }
        """
        edges = KnowledgeGraphEdge.objects.filter(
            metadata__category_scan_id=str(scan.id)
        ).order_by('-weight')[:limit]

        # Build nodes set
        nodes_dict = {}
        edge_list = []

        for edge in edges:
            source_id = f"{edge.source_type}:{edge.source_name}"
            target_id = f"{edge.target_type}:{edge.target_name}"

            if source_id not in nodes_dict:
                nodes_dict[source_id] = {
                    'id': source_id,
                    'type': edge.source_type,
                    'name': edge.source_name,
                    'connections': 0,
                }

            if target_id not in nodes_dict:
                nodes_dict[target_id] = {
                    'id': target_id,
                    'type': edge.target_type,
                    'name': edge.target_name,
                    'connections': 0,
                }

            nodes_dict[source_id]['connections'] += 1
            nodes_dict[target_id]['connections'] += 1

            edge_list.append({
                'source': source_id,
                'target': target_id,
                'relationship': edge.relationship,
                'weight': float(edge.weight),
                'observations': edge.observation_count,
            })

        nodes_list = list(nodes_dict.values())

        # Compute stats
        node_types = Counter(n['type'] for n in nodes_list)
        relationship_types = Counter(e['relationship'] for e in edge_list)

        return {
            'nodes': nodes_list,
            'edges': edge_list,
            'stats': {
                'total_nodes': len(nodes_list),
                'total_edges': len(edge_list),
                'node_type_breakdown': dict(node_types),
                'relationship_type_breakdown': dict(relationship_types),
                'top_nodes': sorted(nodes_list, key=lambda x: -x['connections'])[:10],
            }
        }
