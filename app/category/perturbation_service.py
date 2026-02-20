"""
Prompt Perturbation & Sensitivity Analysis Service.

Systematically tests how specific modifiers affect brand visibility
for a base prompt. Outputs a sensitivity matrix showing which brands
own which modifier territories.

This is the AI equivalent of keyword gap analysis in SEO — but 100x
more actionable because it maps to actual purchase decision modifiers.

Key Outputs:
    1. Sensitivity Matrix:  Brand × Modifier heatmap with scores
    2. Territory Map:       Which brand owns which modifier
    3. Gap Analysis:        Per-brand invisible territories
    4. Opportunity Analysis: Modifiers where brand is close to winning

Usage:
    service = PerturbationAnalysisService()

    # Run perturbation experiment
    scan = service.run_perturbation_experiment(
        category=category,
        base_prompt="best face moisturizer",
        dimensions=['skin_type', 'price', 'ingredients'],
        model='gpt-4o-mini',
    )

    # Get sensitivity matrix
    matrix = service.compute_sensitivity_matrix(scan)

    # Analyze brand territories
    territories = service.analyze_brand_territories(scan, 'ClayCo')
"""

import logging
import math
import re
from collections import defaultdict, Counter
from decimal import Decimal
from typing import Any, Dict, List, Optional, Tuple

from django.db.models import Avg, Count, Q
from django.utils import timezone

from app.category.models import (
    CategoryProfile,
    CategoryPrompt,
    CategoryScan,
    CategoryScanExecution,
    CategoryBrandMention,
    CategoryBrandIndex,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Modifier Taxonomy — Category-aware modifiers by dimension
# ---------------------------------------------------------------------------

# Default modifier taxonomy (works across most consumer categories)
DEFAULT_TAXONOMY = {
    'skin_type': [
        'for dry skin', 'for oily skin', 'for sensitive skin',
        'for combination skin', 'for normal skin', 'for mature skin',
        'for acne-prone skin',
    ],
    'price': [
        'under $20', 'under $30', 'under $50',
        'budget', 'affordable', 'drugstore',
        'mid-range', 'premium', 'luxury',
    ],
    'ingredients': [
        'with retinol', 'with hyaluronic acid', 'with niacinamide',
        'with vitamin C', 'fragrance-free', 'paraben-free',
        'natural ingredients', 'organic', 'clean beauty',
        'vegan', 'cruelty-free',
    ],
    'use_case': [
        'for acne', 'anti-aging', 'for wrinkles',
        'for dark spots', 'for hyperpigmentation',
        'daily use', 'nighttime', 'with SPF',
        'hydrating', 'lightweight', 'non-comedogenic',
    ],
    'demographics': [
        'for dark skin', 'for fair skin', 'for Asian skin',
        'for men', 'for women', 'for teens', 'unisex',
    ],
    'endorsement': [
        'dermatologist recommended', 'clinically tested',
        'dermatologist approved', 'doctor recommended',
        'award-winning', 'bestseller',
    ],
    'format': [
        'cream', 'gel', 'lotion', 'serum', 'oil',
        'balm', 'lightweight formula', 'rich formula',
    ],
}

# Category-specific taxonomy overrides
CATEGORY_TAXONOMY = {
    'skincare': DEFAULT_TAXONOMY,
    'haircare': {
        'hair_type': [
            'for curly hair', 'for straight hair', 'for wavy hair',
            'for fine hair', 'for thick hair', 'for coily hair',
            'for color-treated hair', 'for damaged hair',
        ],
        'concern': [
            'for dry hair', 'for oily scalp', 'for dandruff',
            'for hair loss', 'for frizz', 'for shine',
            'volumizing', 'smoothing',
        ],
        'price': DEFAULT_TAXONOMY['price'],
        'ingredients': [
            'sulfate-free', 'silicone-free', 'paraben-free',
            'natural', 'organic', 'protein-rich',
            'with argan oil', 'with keratin',
        ],
    },
    'food': {
        'dietary': [
            'vegan', 'vegetarian', 'gluten-free',
            'dairy-free', 'organic', 'non-GMO',
            'sugar-free', 'low-carb', 'keto-friendly',
        ],
        'price': DEFAULT_TAXONOMY['price'],
        'use_case': [
            'for breakfast', 'for snacks', 'for kids',
            'high-protein', 'healthy', 'nutritious',
        ],
    },
    'electronics': {
        'price': DEFAULT_TAXONOMY['price'],
        'use_case': [
            'for gaming', 'for work', 'for students',
            'for professionals', 'portable', 'compact',
        ],
        'specs': [
            'high-performance', 'budget-friendly',
            'long battery life', 'lightweight',
            'durable', 'waterproof',
        ],
    },
}


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class PerturbationAnalysisService:
    """
    Systematic prompt perturbation with sensitivity analysis.

    Tests how specific modifiers affect brand visibility for a base prompt.
    Outputs a sensitivity matrix showing brand × modifier performance.
    """

    # ==================================================================
    # PUBLIC: Get modifier taxonomy
    # ==================================================================

    def get_modifier_taxonomy(
        self,
        category_name: str,
        dimensions: Optional[List[str]] = None,
    ) -> Dict[str, List[str]]:
        """
        Get modifier taxonomy for a category.

        Returns category-specific modifiers if available,
        otherwise returns default taxonomy.

        Args:
            category_name: Category name (e.g., "Skincare - Face Moisturizers")
            dimensions: Optional list of dimensions to include.
                        If None, returns all dimensions.

        Returns:
            {
                'skin_type': ['for dry skin', 'for oily skin', ...],
                'price': ['under $20', 'under $50', ...],
                'ingredients': ['with retinol', 'fragrance-free', ...],
            }
        """
        # Detect category type from name
        category_lower = category_name.lower()

        if 'skincare' in category_lower or 'skin' in category_lower:
            taxonomy = CATEGORY_TAXONOMY.get('skincare', DEFAULT_TAXONOMY)
        elif 'hair' in category_lower:
            taxonomy = CATEGORY_TAXONOMY.get('haircare', DEFAULT_TAXONOMY)
        elif 'food' in category_lower or 'snack' in category_lower:
            taxonomy = CATEGORY_TAXONOMY.get('food', DEFAULT_TAXONOMY)
        elif 'electronic' in category_lower or 'tech' in category_lower:
            taxonomy = CATEGORY_TAXONOMY.get('electronics', DEFAULT_TAXONOMY)
        else:
            taxonomy = DEFAULT_TAXONOMY

        # Filter by dimensions if specified
        if dimensions:
            taxonomy = {
                dim: mods
                for dim, mods in taxonomy.items()
                if dim in dimensions
            }

        return taxonomy

    # ==================================================================
    # PUBLIC: Generate perturbations
    # ==================================================================

    def generate_perturbations(
        self,
        base_prompt: str,
        dimensions: List[str],
        category_name: str,
        progressive: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        Generate all perturbation variants of a base prompt.

        Args:
            base_prompt: "best face moisturizer"
            dimensions: ['skin_type', 'price', 'ingredients']
            category_name: Category name for taxonomy lookup
            progressive: If True, use progressive perturbation (fewer modifiers)

        Returns:
            [
                {
                    'text': 'best face moisturizer',
                    'modifier': None,
                    'dimension': None,
                    'is_base': True,
                },
                {
                    'text': 'best face moisturizer for dry skin',
                    'modifier': 'for dry skin',
                    'dimension': 'skin_type',
                    'is_base': False,
                },
                ...
            ]
        """
        taxonomy = self.get_modifier_taxonomy(category_name, dimensions)

        if progressive:
            # Progressive mode: Use fewer modifiers per dimension
            taxonomy = {
                dim: mods[:5]  # Only top 5 modifiers per dimension
                for dim, mods in taxonomy.items()
            }

        perturbations = []

        # Base prompt (no modifier)
        perturbations.append({
            'text': base_prompt,
            'modifier': None,
            'dimension': None,
            'is_base': True,
        })

        # Add modifier variants
        for dimension, modifiers in taxonomy.items():
            for modifier in modifiers:
                perturbed_text = self._apply_modifier(base_prompt, modifier)
                perturbations.append({
                    'text': perturbed_text,
                    'modifier': modifier,
                    'dimension': dimension,
                    'is_base': False,
                })

        logger.info(
            "Generated %d perturbations for base prompt '%s' (dimensions=%s, progressive=%s)",
            len(perturbations), base_prompt[:50], dimensions, progressive,
        )

        return perturbations

    def _apply_modifier(self, base_prompt: str, modifier: str) -> str:
        """
        Apply a modifier to a base prompt.

        Intelligently inserts the modifier into the prompt:
        - After "best X" → "best X for dry skin"
        - Before punctuation → "What moisturizer should I buy for oily skin?"
        - Question format → "What is the best X?" → "What is the best X for dry skin?"
        """
        # Remove trailing punctuation
        stripped = base_prompt.rstrip('?.!')
        punct = base_prompt[len(stripped):] if len(base_prompt) > len(stripped) else ''

        # Handle question format prompts (What is the best X?, Which X should I buy?)
        question_patterns = [
            r'^(What is the best\s+)(.+)$',
            r'^(What are the best\s+)(.+)$',
            r'^(Which\s+)(.+?)(\s+should I buy|\s+is best|\s+do you recommend)(.*)$',
            r'^(What\s+)(.+?)(\s+should I (?:buy|use|choose))(.*)$'
        ]
        
        for pattern in question_patterns:
            match = re.match(pattern, stripped, re.IGNORECASE)
            if match:
                if len(match.groups()) >= 2:
                    if len(match.groups()) == 2:
                        # Simple pattern like "What is the best X"
                        prefix, subject = match.groups()
                        return f"{prefix}{subject} {modifier}{punct}"
                    else:
                        # Complex pattern with multiple groups
                        prefix, subject, middle, suffix = match.groups()
                        return f"{prefix}{subject} {modifier}{middle}{suffix}{punct}"

        # Check if modifier starts with a preposition (for, with, under)
        if modifier.startswith(('for ', 'with ', 'under ', 'in ', 'at ')):
            # Append after the main query
            return f"{stripped} {modifier}{punct}"
        else:
            # Append as-is
            return f"{stripped} {modifier}{punct}"

    # ==================================================================
    # PUBLIC: Run perturbation experiment
    # ==================================================================

    def run_perturbation_experiment(
        self,
        category: CategoryProfile,
        base_prompt: str,
        dimensions: List[str],
        model: str = 'gpt-4o-mini',
        repetitions: int = 1,
        progressive: bool = True,
    ) -> CategoryScan:
        """
        Run systematic perturbation experiment.

        Steps:
            1. Generate all perturbations
            2. Create temporary CategoryPrompt records
            3. Create CategoryScan (scan_type='perturbation')
            4. Execute all prompts via CategoryScanService
            5. Extract brands via CategoryExtractionService
            6. Compute metrics via CategoryMetricsService
            7. Compute sensitivity matrix
            8. Store in scan.metadata['perturbation_analysis']

        Args:
            category: CategoryProfile instance
            base_prompt: Base prompt to perturb
            dimensions: List of modifier dimensions to test
            model: AI model to use
            repetitions: Number of times to run each perturbation (for variance control)
            progressive: Use progressive perturbation (fewer modifiers, cost savings)

        Returns:
            CategoryScan with perturbation results in metadata
        """
        logger.info(
            "Starting perturbation experiment for '%s' (base_prompt='%s', dimensions=%s)",
            category.name, base_prompt[:50], dimensions,
        )

        # Step 1: Generate perturbations
        perturbations = self.generate_perturbations(
            base_prompt=base_prompt,
            dimensions=dimensions,
            category_name=category.name,
            progressive=progressive,
        )

        total_perturbations = len(perturbations)
        total_executions = total_perturbations * repetitions

        logger.info(
            "Generated %d perturbations × %d repetitions = %d total executions",
            total_perturbations, repetitions, total_executions,
        )

        # Step 2: Create CategoryScan
        scan = CategoryScan.objects.create(
            category=category,
            scan_type='perturbation',
            model_used=model,
            total_prompts=total_executions,
            metadata={
                'experiment_type': 'perturbation',
                'base_prompt': base_prompt,
                'dimensions_tested': dimensions,
                'repetitions': repetitions,
                'progressive': progressive,
                'perturbations_count': total_perturbations,
            },
        )
        scan.mark_started()

        # Step 3: Create temporary CategoryPrompt records
        prompt_objects = []
        for i, pert in enumerate(perturbations):
            for rep in range(repetitions):
                prompt = CategoryPrompt.objects.create(
                    category=category,
                    text=pert['text'],
                    stage='awareness',
                    dimension=pert['dimension'] or 'base',
                    prompt_role='experimental',
                    source='perturbation_experiment',
                    is_active=False,  # Temporary, won't appear in regular scans
                    metadata={
                        'perturbation_index': i,
                        'repetition': rep,
                        'is_base': pert['is_base'],
                        'modifier': pert['modifier'],
                        'modifier_dimension': pert['dimension'],
                        'base_prompt': base_prompt,
                    },
                )
                prompt_objects.append(prompt)

        logger.info("Created %d temporary prompts for perturbation scan", len(prompt_objects))

        # Step 4: Execute scan
        try:
            from app.category.scan_service import CategoryScanService
            svc = CategoryScanService()
            svc.execute_scan(scan, prompt_queryset=prompt_objects)
            logger.info("Perturbation scan %s execution complete", scan.id)
        except Exception as exc:
            logger.exception("Perturbation scan execution failed: %s", exc)
            scan.mark_failed(str(exc))
            return scan

        # Step 5: Extract brands
        try:
            scan.mark_status('extracting')
            from app.category.extraction_service import CategoryExtractionService
            CategoryExtractionService().extract_from_scan(scan, use_llm=False)
            logger.info("Perturbation scan %s extraction complete", scan.id)
        except Exception as exc:
            logger.exception("Perturbation scan extraction failed: %s", exc)
            scan.mark_failed(str(exc))
            return scan

        # Step 6: Compute metrics (we need CategoryBrandIndex for sensitivity analysis)
        try:
            scan.mark_status('computing_metrics')
            from app.category.metrics_service import CategoryMetricsService
            CategoryMetricsService().compute_metrics(scan)
            logger.info("Perturbation scan %s metrics complete", scan.id)
        except Exception as exc:
            logger.exception("Perturbation scan metrics failed: %s", exc)
            scan.mark_failed(str(exc))
            return scan

        # Step 7: Compute sensitivity matrix
        try:
            scan.mark_status('analyzing')
            sensitivity_matrix = self.compute_sensitivity_matrix(scan)
            territory_map = self.get_territory_map(scan)

            # Store in metadata
            metadata = scan.metadata or {}
            metadata['perturbation_analysis'] = {
                'sensitivity_matrix': sensitivity_matrix,
                'territory_map': territory_map,
                'computed_at': timezone.now().isoformat(),
            }
            scan.metadata = metadata
            scan.save(update_fields=['metadata', 'updated_at'])

            logger.info(
                "Perturbation analysis complete for scan %s: %d brands, %d modifiers",
                scan.id, len(sensitivity_matrix), len(territory_map),
            )
        except Exception as exc:
            logger.exception("Perturbation analysis computation failed: %s", exc)
            scan.mark_failed(str(exc))
            return scan

        scan.mark_completed()
        return scan

    # ==================================================================
    # PRIVATE: Statistical significance testing
    # ==================================================================

    def _compute_significance(
        self,
        base_count: int,
        base_total: int,
        modified_count: int,
        modified_total: int,
    ) -> Tuple[float, bool]:
        """
        Compute statistical significance using a proportion z-test.

        Tests whether the difference between base_rate and modified_rate
        is statistically significant (p < 0.05).

        Args:
            base_count: Number of mentions in base condition
            base_total: Total executions in base condition
            modified_count: Number of mentions in modified condition
            modified_total: Total executions in modified condition

        Returns:
            (p_value, is_significant)
        """
        if base_total == 0 or modified_total == 0:
            return 1.0, False

        # Calculate proportions
        p1 = base_count / base_total
        p2 = modified_count / modified_total

        # If both proportions are 0 or 1, no meaningful test
        if (p1 == 0 and p2 == 0) or (p1 == 1 and p2 == 1):
            return 1.0, False

        # Pooled proportion for the null hypothesis
        total_successes = base_count + modified_count
        total_observations = base_total + modified_total
        
        if total_successes == 0:
            return 1.0, False
            
        pooled_p = total_successes / total_observations

        # Standard error under null hypothesis
        se = math.sqrt(pooled_p * (1 - pooled_p) * (1/base_total + 1/modified_total))

        if se == 0:
            return 1.0, False

        # Z-score
        z_score = (p2 - p1) / se

        # Two-tailed p-value using normal approximation
        p_value = 2 * (1 - self._normal_cdf(abs(z_score)))

        is_significant = p_value < 0.05

        return p_value, is_significant

    def _normal_cdf(self, z: float) -> float:
        """
        Approximate standard normal CDF using error function.
        """
        return 0.5 * (1 + math.erf(z / math.sqrt(2)))

    def _compute_confidence_interval(
        self,
        base_count: int,
        base_total: int,
        modified_count: int,
        modified_total: int,
        confidence_level: float = 0.95,
    ) -> Tuple[float, float]:
        """
        Compute confidence interval for the sensitivity score using Wilson score interval.

        The sensitivity score is (modified_rate - base_rate) / base_rate.
        We approximate the CI by computing CIs for each rate and propagating the error.

        Args:
            base_count: Number of mentions in base condition
            base_total: Total executions in base condition
            modified_count: Number of mentions in modified condition
            modified_total: Total executions in modified condition
            confidence_level: Confidence level (default 0.95 for 95% CI)

        Returns:
            (confidence_low, confidence_high)
        """
        if base_total == 0 or modified_total == 0:
            return 0.0, 0.0

        z_score = 1.96  # For 95% CI

        # Base rate CI using Wilson score interval
        base_rate = base_count / base_total
        base_se = math.sqrt(base_rate * (1 - base_rate) / base_total)
        base_ci_low = max(0, base_rate - z_score * base_se)
        base_ci_high = min(1, base_rate + z_score * base_se)

        # Modified rate CI
        modified_rate = modified_count / modified_total
        modified_se = math.sqrt(modified_rate * (1 - modified_rate) / modified_total)
        modified_ci_low = max(0, modified_rate - z_score * modified_se)
        modified_ci_high = min(1, modified_rate + z_score * modified_se)

        # Sensitivity score CI (approximate using delta method)
        if base_rate > 0:
            # Lower bound: use low modified rate, high base rate
            if base_ci_high > 0:
                sensitivity_low = (modified_ci_low - base_ci_high) / base_ci_high
            else:
                sensitivity_low = -1.0

            # Upper bound: use high modified rate, low base rate
            if base_ci_low > 0:
                sensitivity_high = (modified_ci_high - base_ci_low) / base_ci_low
            else:
                sensitivity_high = 1.0 if modified_ci_high > 0 else 0.0
        else:
            # Base rate is 0, so we can only compute if modified rate > 0
            sensitivity_low = 0.0 if modified_ci_low == 0 else 1.0
            sensitivity_high = 1.0 if modified_ci_high > 0 else 0.0

        return round(sensitivity_low, 2), round(sensitivity_high, 2)

    # ==================================================================
    # PUBLIC: Compute sensitivity matrix
    # ==================================================================

    def compute_sensitivity_matrix(
        self,
        scan: CategoryScan,
    ) -> Dict[str, Dict[str, Dict[str, Any]]]:
        """
        Compute brand × modifier sensitivity scores with statistical significance.

        Formula:
            sensitivity_score = (modified_mention_rate - base_mention_rate) / base_mention_rate

        Args:
            scan: CategoryScan with perturbation executions

        Returns:
            {
                'CeraVe': {
                    'for dry skin': {
                        'sensitivity': +0.25,
                        'p_value': 0.032,
                        'is_significant': True,
                        'confidence_low': 0.12,
                        'confidence_high': 0.38
                    },
                    'for oily skin': {
                        'sensitivity': -0.10,
                        'p_value': 0.156,
                        'is_significant': False,
                        'confidence_low': -0.25,
                        'confidence_high': 0.05
                    },
                },
                'ClayCo': {
                    'for dry skin': {
                        'sensitivity': -0.05,
                        'p_value': 0.723,
                        'is_significant': False,
                        'confidence_low': -0.18,
                        'confidence_high': 0.08
                    },
                },
            }
        """
        # Get all executions for this scan
        executions = CategoryScanExecution.objects.filter(
            scan=scan,
            status='completed',
        ).select_related('prompt')

        if not executions.exists():
            logger.warning("No completed executions found for scan %s", scan.id)
            return {}

        # Get brand mentions for this scan
        mentions_qs = CategoryBrandMention.objects.filter(scan=scan)

        # Group executions by modifier
        executions_by_modifier: Dict[Optional[str], List] = defaultdict(list)
        for ex in executions:
            modifier = (ex.prompt.metadata or {}).get('modifier')
            executions_by_modifier[modifier].append(ex)

        # Get base executions (modifier = None)
        base_executions = executions_by_modifier.get(None, [])
        if not base_executions:
            logger.warning("No base executions found for scan %s", scan.id)
            return {}

        base_execution_ids = [ex.id for ex in base_executions]

        # Compute base mention rates per brand
        base_mentions = mentions_qs.filter(execution_id__in=base_execution_ids)
        base_brand_counts = Counter()
        for mention in base_mentions:
            base_brand_counts[mention.brand_name] += 1

        base_total = len(base_executions)
        base_mention_rates = {
            brand: count / base_total
            for brand, count in base_brand_counts.items()
        }

        logger.info(
            "Base mention rates computed for %d brands (base_total=%d)",
            len(base_mention_rates), base_total,
        )

        # Compute mention rates for each modifier
        sensitivity_matrix: Dict[str, Dict[str, Dict[str, Any]]] = defaultdict(dict)

        for modifier, mod_executions in executions_by_modifier.items():
            if modifier is None:
                continue  # Skip base

            mod_execution_ids = [ex.id for ex in mod_executions]
            mod_mentions = mentions_qs.filter(execution_id__in=mod_execution_ids)

            mod_brand_counts = Counter()
            for mention in mod_mentions:
                mod_brand_counts[mention.brand_name] += 1

            mod_total = len(mod_executions)

            # Compute sensitivity for each brand
            all_brands = set(base_mention_rates.keys()) | set(mod_brand_counts.keys())

            for brand in all_brands:
                base_count = base_brand_counts.get(brand, 0)
                base_rate = base_mention_rates.get(brand, 0)
                mod_count = mod_brand_counts.get(brand, 0)
                mod_rate = mod_count / mod_total if mod_total > 0 else 0

                # Sensitivity formula
                if base_rate > 0:
                    sensitivity = (mod_rate - base_rate) / base_rate
                elif mod_rate > 0:
                    # Brand didn't appear in base but appears with modifier
                    sensitivity = 1.0
                else:
                    # Brand doesn't appear in either
                    sensitivity = 0.0

                # Compute statistical significance
                p_value, is_significant = self._compute_significance(
                    base_count, base_total, mod_count, mod_total
                )

                # Compute confidence interval
                confidence_low, confidence_high = self._compute_confidence_interval(
                    base_count, base_total, mod_count, mod_total
                )

                # Store all metrics
                sensitivity_matrix[brand][modifier] = {
                    'sensitivity': round(sensitivity, 2),
                    'p_value': round(p_value, 3),
                    'is_significant': is_significant,
                    'confidence_low': confidence_low,
                    'confidence_high': confidence_high,
                }

        # Convert to regular dict
        return dict(sensitivity_matrix)

    # ==================================================================
    # PUBLIC: Territory analysis
    # ==================================================================

    def analyze_brand_territories(
        self,
        scan: CategoryScan,
        brand_name: str,
    ) -> Dict[str, Any]:
        """
        Analyze which modifier territories a brand owns/contests/is invisible in.

        Returns:
            {
                'brand': 'ClayCo',
                'owned_territories': ['natural ingredients', 'organic'],
                'advantage_modifiers': ['for dry skin', 'fragrance-free'],
                'neutral_modifiers': ['daily use', 'lightweight'],
                'weak_modifiers': ['under $20', 'for teens'],
                'invisible_in': ['dermatologist recommended', 'clinical'],
                'opportunities': [
                    {
                        'modifier': 'under $30',
                        'current_rank': 2,
                        'gap_to_first': 0.05,
                        'insight': "You're 5% away from winning 'under $30'"
                    }
                ],
                'vulnerabilities': [
                    {
                        'modifier': 'for sensitive skin',
                        'sensitivity': -0.60,
                        'insight': 'You disappear for "sensitive skin" queries'
                    }
                ],
            }
        """
        # Get sensitivity matrix from metadata
        metadata = scan.metadata or {}
        analysis_data = metadata.get('perturbation_analysis', {})
        sensitivity_matrix = analysis_data.get('sensitivity_matrix', {})

        brand_sensitivities = sensitivity_matrix.get(brand_name, {})
        if not brand_sensitivities:
            return {
                'brand': brand_name,
                'error': f'No sensitivity data found for brand "{brand_name}"',
            }

        # Categorize modifiers by sensitivity score
        owned = []        # sensitivity >= +0.50
        advantage = []    # +0.20 to +0.50
        neutral = []      # -0.20 to +0.20
        weak = []         # -0.50 to -0.20
        invisible = []    # <= -0.50

        for modifier, metrics in brand_sensitivities.items():
            # Handle both old format (float) and new format (dict)
            if isinstance(metrics, dict):
                score = metrics.get('sensitivity', 0)
                is_significant = metrics.get('is_significant', False)
                
                # Only flag territories/gaps as meaningful if statistically significant
                if not is_significant and abs(score) < 0.30:
                    # If not significant and not a large effect, treat as neutral
                    neutral.append(modifier)
                    continue
            else:
                # Legacy format (just sensitivity score)
                score = metrics

            if score >= 0.50:
                owned.append(modifier)
            elif score >= 0.20:
                advantage.append(modifier)
            elif score >= -0.20:
                neutral.append(modifier)
            elif score >= -0.50:
                weak.append(modifier)
            else:
                invisible.append(modifier)

        # Find opportunities (brand ranks #2)
        opportunities = self._find_opportunities(scan, brand_name, sensitivity_matrix)

        # Find vulnerabilities (high negative sensitivity)
        vulnerabilities = []
        for modifier in invisible + weak:
            metrics = brand_sensitivities[modifier]
            # Handle both old format (float) and new format (dict)
            if isinstance(metrics, dict):
                score = metrics.get('sensitivity', 0)
                is_significant = metrics.get('is_significant', False)
                # Only flag as vulnerability if statistically significant or large effect
                if score < -0.30 and (is_significant or score < -0.50):
                    vulnerabilities.append({
                        'modifier': modifier,
                        'sensitivity': score,
                        'p_value': metrics.get('p_value', 1.0),
                        'is_significant': is_significant,
                        'insight': self._generate_vulnerability_insight(modifier, score),
                    })
            else:
                # Legacy format
                score = metrics
                if score < -0.30:
                    vulnerabilities.append({
                        'modifier': modifier,
                        'sensitivity': score,
                        'insight': self._generate_vulnerability_insight(modifier, score),
                    })

        return {
            'brand': brand_name,
            'owned_territories': sorted(owned),
            'advantage_modifiers': sorted(advantage),
            'neutral_modifiers': sorted(neutral),
            'weak_modifiers': sorted(weak),
            'invisible_in': sorted(invisible),
            'opportunities': opportunities,
            'vulnerabilities': vulnerabilities,
        }

    def _find_opportunities(
        self,
        scan: CategoryScan,
        brand_name: str,
        sensitivity_matrix: Dict[str, Dict[str, float]],
    ) -> List[Dict[str, Any]]:
        """
        Find modifiers where brand ranks #2 and is close to #1.

        These are actionable opportunities — small changes could flip the ranking.
        """
        opportunities = []

        brand_sensitivities = sensitivity_matrix.get(brand_name, {})

        # For each modifier, rank all brands by sensitivity
        all_modifiers = set()
        for brand_scores in sensitivity_matrix.values():
            all_modifiers.update(brand_scores.keys())

        for modifier in all_modifiers:
            # Get all brands' scores for this modifier
            brand_scores = []
            for brand, scores in sensitivity_matrix.items():
                modifier_data = scores.get(modifier, {})
                if isinstance(modifier_data, dict):
                    score = modifier_data.get('sensitivity', 0)
                    is_significant = modifier_data.get('is_significant', False)
                    # Only consider brands with meaningful visibility (score > -0.20 or significant)
                    if score > -0.20 or is_significant:
                        brand_scores.append((brand, score))
                else:
                    # Legacy format
                    score = modifier_data
                    if score > -0.20:
                        brand_scores.append((brand, score))

            # Sort by score descending
            brand_scores.sort(key=lambda x: -x[1])

            # Check if our brand is #2
            if len(brand_scores) >= 2 and brand_scores[1][0] == brand_name:
                first_brand, first_score = brand_scores[0]
                _, second_score = brand_scores[1]
                gap = first_score - second_score

                # Only flag as opportunity if gap is small (<0.15)
                if 0 < gap < 0.15:
                    opportunities.append({
                        'modifier': modifier,
                        'current_rank': 2,
                        'leader': first_brand,
                        'gap_to_first': round(gap, 2),
                        'insight': self._generate_opportunity_insight(modifier, gap),
                    })

        # Sort by gap (smallest gap = biggest opportunity)
        opportunities.sort(key=lambda x: x['gap_to_first'])

        return opportunities[:5]  # Top 5 opportunities

    def _generate_opportunity_insight(self, modifier: str, gap: float) -> str:
        """Generate actionable insight for an opportunity."""
        gap_pct = int(gap * 100)
        return f"You're {gap_pct}% away from winning '{modifier}' — small content updates could flip this"

    def _generate_vulnerability_insight(self, modifier: str, score: float) -> str:
        """Generate actionable insight for a vulnerability."""
        if score <= -0.50:
            return f"You disappear entirely for '{modifier}' queries — major representation gap"
        else:
            return f"Weak visibility for '{modifier}' — content gap to address"

    # ==================================================================
    # PUBLIC: Territory map
    # ==================================================================

    def get_territory_map(
        self,
        scan: CategoryScan,
    ) -> Dict[str, str]:
        """
        Map which brand owns which modifier territory.

        A brand "owns" a territory if it has the highest sensitivity score
        for that modifier, the score is >= +0.30, AND the result is 
        statistically significant (p < 0.05).

        Returns:
            {
                'dermatologist recommended': 'CeraVe',
                'natural ingredients': 'ClayCo',
                'under $30': 'Neutrogena',
            }
        """
        metadata = scan.metadata or {}
        analysis_data = metadata.get('perturbation_analysis', {})
        sensitivity_matrix = analysis_data.get('sensitivity_matrix', {})

        if not sensitivity_matrix:
            # Compute if not yet stored
            sensitivity_matrix = self.compute_sensitivity_matrix(scan)

        # For each modifier, find the brand with highest sensitivity
        all_modifiers = set()
        for brand_scores in sensitivity_matrix.values():
            all_modifiers.update(brand_scores.keys())

        territory_map = {}

        for modifier in all_modifiers:
            # Get all brands' scores for this modifier
            brand_data = []
            for brand, scores in sensitivity_matrix.items():
                modifier_data = scores.get(modifier, {})
                if isinstance(modifier_data, dict):
                    score = modifier_data.get('sensitivity', 0)
                    is_significant = modifier_data.get('is_significant', False)
                    brand_data.append((brand, score, is_significant))
                else:
                    # Legacy format - assume significant if score is large enough
                    score = modifier_data
                    is_significant = abs(score) >= 0.30
                    brand_data.append((brand, score, is_significant))

            # Sort by score descending
            brand_data.sort(key=lambda x: -x[1])

            if brand_data:
                top_brand, top_score, top_is_significant = brand_data[0]
                # Only assign ownership if score is strong (>= +0.30) AND statistically significant
                if top_score >= 0.30 and top_is_significant:
                    territory_map[modifier] = top_brand

        return territory_map

    # ==================================================================
    # PUBLIC: Get experiment history
    # ==================================================================

    def get_experiment_history(
        self,
        category: CategoryProfile,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        Get recent perturbation experiments for a category.

        Returns:
            [
                {
                    'scan_id': 'uuid',
                    'base_prompt': 'best face moisturizer',
                    'dimensions_tested': ['skin_type', 'price'],
                    'perturbations_count': 25,
                    'brands_analyzed': 12,
                    'created_at': '2026-02-17T10:30:00Z',
                },
                ...
            ]
        """
        scans = CategoryScan.objects.filter(
            category=category,
            scan_type='perturbation',
            status='completed',
        ).order_by('-created_at')[:limit]

        history = []
        for scan in scans:
            metadata = scan.metadata or {}
            analysis = metadata.get('perturbation_analysis', {})
            sensitivity_matrix = analysis.get('sensitivity_matrix', {})

            history.append({
                'scan_id': str(scan.id),
                'base_prompt': metadata.get('base_prompt', ''),
                'dimensions_tested': metadata.get('dimensions_tested', []),
                'perturbations_count': metadata.get('perturbations_count', 0),
                'brands_analyzed': len(sensitivity_matrix),
                'created_at': scan.created_at.isoformat(),
            })

        return history
