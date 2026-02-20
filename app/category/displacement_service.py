"""
Competitive Displacement Service — The SUBSTITUTION Layer

Analyzes competitive dynamics to understand:
- When Brand A wins, who loses?
- Who are your REAL competitors (vs stated competitors)?
- Substitution patterns: "If not Brand A, then Brand B"
- Competitive adjacency: which brands compete directly?
- Journey-based competition mapping
- Statistically significant competitive relationships

Core capabilities:
1. Competitive adjacency matrix (directional, statistically tested)
2. Displacement matrix (relative displacement with p-values)
3. Head-to-head win/loss tracking with conditions
4. Competitive journey analysis (funnel stage competition)
5. Substitution flow analysis (with brand strength weighting)
6. Integration with competitor analysis models
7. Temporal shift detection (did competitive dynamics change?)

Author: AI Brand Intelligence Team
Version: 2.0 - Enhanced with statistical rigor and competitive intelligence
"""

import logging
import math
from collections import defaultdict, Counter
from typing import Dict, List, Tuple, Optional, Any, Union, TYPE_CHECKING
from decimal import Decimal
import numpy as np
from django.utils import timezone

# Statistical testing
try:
    from scipy import stats
    from scipy.stats import chi2_contingency, fisher_exact
    SCIPY_AVAILABLE = True
except ImportError:
    # Fallback for environments without scipy
    SCIPY_AVAILABLE = False
    logging.warning("SciPy not available. Statistical significance tests will be disabled.")
    # Create dummy functions to avoid import errors
    def fisher_exact(*args, **kwargs):
        return None, 1.0
    def chi2_contingency(*args, **kwargs):
        return 0, 1.0, 0, None

from django.db.models import Q, Count, Avg, F
from django.db import transaction

from app.category.models import (
    CategoryScan,
    CategoryScanExecution,
    CategoryBrandMention,
    CategoryBrandIndex,
)

# Conditional imports to avoid circular dependencies
if TYPE_CHECKING:
    from app.sampling.models import SamplingRun

try:
    from app.competitor.models import CompetitorAnalysis
    from app.competitor.services import CompetitorAnalysisService
    COMPETITOR_APP_AVAILABLE = True
except ImportError:
    COMPETITOR_APP_AVAILABLE = False
    logging.warning("Competitor app not available. Integration features will be limited.")

logger = logging.getLogger(__name__)


class CompetitiveDisplacementService:
    """
    Service for analyzing competitive displacement and adjacency patterns.

    Uses existing data from category scans to compute:
    - Adjacency scores (how closely brands compete)
    - Displacement dynamics (when X wins, who loses?)
    - Substitution patterns (if not X, then Y)
    """

    # =========================================================================
    # 1. Competitive Adjacency Matrix
    # =========================================================================

    def compute_adjacency_matrix(
        self,
        scan: CategoryScan,
        min_mention_rate: float = 5.0
    ) -> Dict[str, Any]:
        """
        Compute brand × brand adjacency scores.

        Adjacency score = weighted combination of:
        - Co-occurrence rate (how often brands appear together)
        - Modifier overlap (how many territories both brands win)
        - Narrative distance (embedding similarity if available)

        Args:
            scan: CategoryScan to analyze
            min_mention_rate: Only include brands with mention_rate >= this %

        Returns:
            {
                'brands': [brand names],
                'matrix': [[adjacency scores]], (brand i × brand j)
                'top_pairs': [{'brand1': str, 'brand2': str, 'score': float}, ...]
            }
        """
        # Get brands with sufficient mention rate
        brands = list(
            CategoryBrandIndex.objects.filter(
                scan=scan,
                mention_rate__gte=min_mention_rate
            )
            .order_by('-mention_rate')
            .values_list('brand_name', flat=True)
        )

        if len(brands) < 2:
            return {'error': 'Need at least 2 brands with sufficient mention rate'}

        n = len(brands)
        matrix = [[0.0 for _ in range(n)] for _ in range(n)]

        # Get co-occurrence data
        co_occurrence = self._compute_co_occurrence(scan, brands)

        # Get modifier overlap (from perturbation data if available)
        modifier_overlap = self._compute_modifier_overlap(scan, brands)

        # Compute adjacency for each pair
        for i, brand1 in enumerate(brands):
            for j, brand2 in enumerate(brands):
                if i == j:
                    matrix[i][j] = 1.0  # Self-adjacency = 1
                    continue

                # Component 1: Co-occurrence rate (0.5 weight)
                co_occur_score = co_occurrence.get((brand1, brand2), 0.0)

                # Component 2: Modifier overlap (0.3 weight)
                overlap_score = modifier_overlap.get((brand1, brand2), 0.0)

                # Component 3: Narrative distance (0.2 weight) — placeholder for now
                # TODO: Implement embedding distance when embeddings are available
                narrative_score = 0.0

                adjacency = (
                    co_occur_score * 0.5 +
                    overlap_score * 0.3 +
                    narrative_score * 0.2
                )

                matrix[i][j] = round(adjacency, 3)

        # Find top pairs
        top_pairs = []
        for i in range(n):
            for j in range(i + 1, n):
                if matrix[i][j] > 0.1:  # Threshold for significance
                    top_pairs.append({
                        'brand1': brands[i],
                        'brand2': brands[j],
                        'adjacency_score': matrix[i][j],
                    })

        top_pairs.sort(key=lambda x: -x['adjacency_score'])

        return {
            'brands': brands,
            'matrix': matrix,
            'top_pairs': top_pairs[:20],
        }

    def _compute_co_occurrence(
        self,
        scan: CategoryScan,
        brands: List[str]
    ) -> Dict[Tuple[str, str], float]:
        """
        Compute co-occurrence rates for brand pairs.

        Co-occurrence = % of prompts where both brands appear together
        """
        # Get all executions
        executions = scan.executions.filter(status='completed').prefetch_related('brand_mentions')

        co_occur_counts = defaultdict(int)
        brand_appear_counts = defaultdict(int)
        total_executions = 0

        for execution in executions:
            total_executions += 1
            mentioned = set(
                execution.brand_mentions.filter(brand_name__in=brands)
                .values_list('brand_name', flat=True)
            )

            # Count individual appearances
            for brand in mentioned:
                brand_appear_counts[brand] += 1

            # Count co-occurrences
            mentioned_list = list(mentioned)
            for i, b1 in enumerate(mentioned_list):
                for b2 in mentioned_list[i+1:]:
                    # Normalize order
                    pair = tuple(sorted([b1, b2]))
                    co_occur_counts[pair] += 1

        if total_executions == 0:
            return {}

        # Compute rates
        co_occur_rates = {}
        for (b1, b2), count in co_occur_counts.items():
            # Rate = co-occur count / min(b1 appearances, b2 appearances)
            denominator = min(brand_appear_counts[b1], brand_appear_counts[b2])
            if denominator > 0:
                rate = count / denominator
                co_occur_rates[(b1, b2)] = rate
                co_occur_rates[(b2, b1)] = rate  # Symmetric

        return co_occur_rates

    def _compute_modifier_overlap(
        self,
        scan: CategoryScan,
        brands: List[str]
    ) -> Dict[Tuple[str, str], float]:
        """
        Compute DIRECTIONAL modifier territory overlap from perturbation data.
        
        FIXED: Competition is asymmetric - Brand A losing to B doesn't mean B loses to A.
        This captures directional competitive pressure and territory ownership.
        
        Returns:
            Dict with (brand_A, brand_B) -> displacement_score
            where displacement_score = how much brand_A loses when brand_B dominates territory
        """
        metadata = scan.metadata or {}
        perturbation = metadata.get('perturbation_analysis', {})
        sensitivity_matrix = perturbation.get('sensitivity_matrix', {})

        if not sensitivity_matrix:
            return {}

        # Build truly directional displacement matrix
        directional_overlap = {}
        
        # For each brand pair, compute asymmetric competitive displacement
        for brand_a in brands:
            for brand_b in brands:
                if brand_a == brand_b:
                    continue
                
                brand_a_modifiers = sensitivity_matrix.get(brand_a, {})
                brand_b_modifiers = sensitivity_matrix.get(brand_b, {})
                
                if not brand_a_modifiers or not brand_b_modifiers:
                    continue
                
                # Find territories where B has strong advantage (positive scores > 0.3)
                b_dominant_territories = {
                    mod: score for mod, score in brand_b_modifiers.items() 
                    if score > 0.3
                }
                
                if not b_dominant_territories:
                    continue
                
                # Calculate how much A loses in B's dominant territories
                displacement_effects = []
                territory_count = 0
                
                for modifier, b_strength in b_dominant_territories.items():
                    if modifier in brand_a_modifiers:
                        a_performance = brand_a_modifiers[modifier]
                        
                        # Displacement = B's advantage over A in this territory
                        # Only count if A actually loses (negative performance)
                        if a_performance < -0.1:  # A loses in this territory
                            territory_displacement = b_strength + abs(a_performance)
                            displacement_effects.append(territory_displacement)
                        territory_count += 1
                
                if displacement_effects and territory_count > 0:
                    # Average displacement weighted by territory coverage
                    avg_displacement = sum(displacement_effects) / len(displacement_effects)
                    territory_coverage = len(displacement_effects) / territory_count
                    
                    # Final displacement score: strength × coverage
                    final_displacement = avg_displacement * territory_coverage
                    
                    if final_displacement > 0.15:  # Only store significant displacements
                        directional_overlap[(brand_a, brand_b)] = round(final_displacement, 3)

        return directional_overlap

    # =========================================================================
    # 2. Displacement Matrix
    # =========================================================================

    def compute_displacement_matrix(
        self,
        scan: CategoryScan,
        modifier: Optional[str] = None
    ) -> Dict[str, Any]:
        """
        Compute displacement dynamics for a specific modifier or overall.

        For each brand pair (A, B):
        - When A is #1, what happens to B's mention rate?
        - Displacement = B's baseline mention rate - B's mention rate when A wins

        Args:
            scan: CategoryScan to analyze
            modifier: Specific modifier to analyze (e.g., "for dry skin")
                     If None, analyzes overall dynamics

        Returns:
            {
                'modifier': str or 'overall',
                'brands': [brand names],
                'displacement': {
                    'BrandA': {
                        'BrandB': displacement_score,  # Positive = B loses when A wins
                        'BrandC': displacement_score,
                    },
                    ...
                },
                'beneficiaries': {
                    'BrandA': [brands that benefit when A doesn't win],
                }
            }
        """
        # Get top brands
        brands = list(
            CategoryBrandIndex.objects.filter(scan=scan, mention_rate__gte=5.0)
            .order_by('-mention_rate')
            .values_list('brand_name', flat=True)
        )

        if len(brands) < 2:
            return {'error': 'Need at least 2 brands to analyze displacement'}

        if modifier:
            # Analyze specific modifier (requires perturbation data)
            return self._compute_modifier_displacement(scan, modifier, brands)
        else:
            # Analyze overall displacement based on first-mention
            return self._compute_overall_displacement(scan, brands)

    def _compute_overall_displacement(
        self,
        scan: CategoryScan,
        brands: List[str]
    ) -> Dict[str, Any]:
        """Compute overall displacement based on mention position."""
        # Group executions by who appears first
        executions = scan.executions.filter(status='completed').prefetch_related('brand_mentions')

        first_brand_groups = defaultdict(list)  # brand -> [execution_ids where brand is first]
        baseline_mentions = defaultdict(int)  # brand -> total mentions

        for execution in executions:
            mentions = list(
                execution.brand_mentions.filter(brand_name__in=brands)
                .order_by('mention_position')
            )

            # Track baseline
            for mention in mentions:
                baseline_mentions[mention.brand_name] += 1

            # Track first mention
            if mentions:
                first_brand = mentions[0].brand_name
                first_brand_groups[first_brand].append(execution.id)

        total_executions = executions.count()

        # Compute displacement for each pair
        displacement = {}
        beneficiaries = defaultdict(list)

        for winner_brand in brands:
            displacement[winner_brand] = {}
            winner_executions = first_brand_groups[winner_brand]

            if not winner_executions:
                continue

            # Baseline mention rates
            baseline_rate = {
                brand: (baseline_mentions[brand] / total_executions * 100)
                for brand in brands
            }

            # Mention rates when winner_brand is first
            mentions_when_winner = defaultdict(int)
            for exec_id in winner_executions:
                execution = executions.get(id=exec_id)
                mentioned = set(
                    execution.brand_mentions.filter(brand_name__in=brands)
                    .values_list('brand_name', flat=True)
                )
                for brand in mentioned:
                    mentions_when_winner[brand] += 1

            rate_when_winner = {
                brand: (mentions_when_winner[brand] / len(winner_executions) * 100)
                for brand in brands
            }

            # Compute IMPROVED RELATIVE displacement with enhanced statistical significance
            for other_brand in brands:
                if other_brand == winner_brand:
                    continue

                baseline = baseline_rate[other_brand]
                when_winner = rate_when_winner[other_brand]
                
                if baseline <= 0.1:  # Skip brands with very low baseline (< 0.1%)
                    continue
                
                # IMPROVED: Use proper relative displacement formula
                # Handle edge cases where when_winner could be 0 or higher than baseline
                if when_winner == 0:
                    relative_displacement = 1.0  # Complete displacement
                elif when_winner > baseline:
                    # Negative displacement = brand actually gains when competitor wins
                    relative_displacement = -(when_winner - baseline) / baseline
                else:
                    # Standard displacement = (baseline - modified) / baseline
                    relative_displacement = (baseline - when_winner) / baseline
                
                # Calculate ENHANCED statistical significance
                mentions_when_winner_count = mentions_when_winner[other_brand]
                not_mentions_when_winner = len(winner_executions) - mentions_when_winner_count
                
                mentions_when_not_winner = baseline_mentions[other_brand] - mentions_when_winner_count
                not_mentions_when_not_winner = (total_executions - len(winner_executions)) - mentions_when_not_winner
                
                # Ensure non-negative counts for contingency table
                not_mentions_when_not_winner = max(0, not_mentions_when_not_winner)
                mentions_when_not_winner = max(0, mentions_when_not_winner)
                
                # Enhanced statistical significance test
                if SCIPY_AVAILABLE and len(winner_executions) >= 10:
                    # Use Fisher's exact test for small samples, chi-square for large
                    contingency_table = [
                        [mentions_when_winner_count, not_mentions_when_winner],
                        [mentions_when_not_winner, not_mentions_when_not_winner]
                    ]
                    
                    try:
                        if len(winner_executions) < 30:
                            # Fisher's exact test for small samples
                            _, p_value = fisher_exact(contingency_table)
                        else:
                            # Chi-square test for larger samples  
                            chi2, p_value, _, _ = chi2_contingency(contingency_table)
                        
                        # Bonferroni correction for multiple comparisons
                        p_value_corrected = min(1.0, p_value * len(brands))
                        
                    except (ValueError, ZeroDivisionError):
                        p_value = 1.0
                        p_value_corrected = 1.0
                else:
                    # Enhanced heuristic when scipy not available
                    sample_size = len(winner_executions)
                    effect_size = abs(relative_displacement)
                    
                    # More sophisticated p-value estimation
                    if sample_size >= 50 and effect_size > 0.4:
                        p_value = 0.001  # Very significant
                    elif sample_size >= 30 and effect_size > 0.3:
                        p_value = 0.01   # Significant
                    elif sample_size >= 20 and effect_size > 0.2:
                        p_value = 0.05   # Marginally significant
                    else:
                        p_value = 0.2    # Not significant
                    
                    p_value_corrected = min(1.0, p_value * len(brands))
                
                # Only include statistically significant relationships (p < 0.05)
                is_significant = p_value_corrected < 0.05
                
                # Calculate confidence interval for displacement
                if SCIPY_AVAILABLE and len(winner_executions) >= 10:
                    try:
                        # Approximate 95% confidence interval for proportion difference
                        p1 = mentions_when_winner_count / len(winner_executions)
                        p2 = mentions_when_not_winner / (total_executions - len(winner_executions))
                        
                        se = ((p1 * (1 - p1) / len(winner_executions)) + 
                              (p2 * (1 - p2) / (total_executions - len(winner_executions)))) ** 0.5
                        
                        margin = 1.96 * se  # 95% CI
                        ci_lower = relative_displacement - margin
                        ci_upper = relative_displacement + margin
                    except:
                        ci_lower = ci_upper = None
                else:
                    ci_lower = ci_upper = None
                
                displacement[winner_brand][other_brand] = {
                    'relative_displacement': round(relative_displacement, 3),
                    'absolute_displacement': round(baseline - when_winner, 2),
                    'p_value': round(p_value_corrected, 4),
                    'p_value_raw': round(p_value, 4) if 'p_value' in locals() else None,
                    'is_significant': is_significant,
                    'baseline_rate': round(baseline, 2),
                    'rate_when_competing': round(when_winner, 2),
                    'sample_size': len(winner_executions),
                    'confidence_interval': {
                        'lower': round(ci_lower, 3) if ci_lower is not None else None,
                        'upper': round(ci_upper, 3) if ci_upper is not None else None
                    },
                    'effect_magnitude': 'large' if abs(relative_displacement) > 0.5 else 
                                      'medium' if abs(relative_displacement) > 0.3 else 'small'
                }

        # Find beneficiaries (brands that rise when others don't win)
        for brand in brands:
            # When brand is NOT first, who benefits?
            non_winner_executions = [
                ex.id for ex in executions
                if ex.id not in first_brand_groups[brand]
            ]

            if not non_winner_executions:
                continue

            mentions_when_not_winner = defaultdict(int)
            for exec_id in non_winner_executions:
                execution = executions.get(id=exec_id)
                mentioned = set(
                    execution.brand_mentions.filter(brand_name__in=brands)
                    .values_list('brand_name', flat=True)
                )
                for b in mentioned:
                    mentions_when_not_winner[b] += 1

            # Find brands with elevated mention rates
            for other_brand in brands:
                if other_brand == brand:
                    continue

                baseline = baseline_mentions[other_brand] / total_executions
                when_not_winner = mentions_when_not_winner[other_brand] / len(non_winner_executions)

                if when_not_winner > baseline * 1.2:  # 20% boost
                    beneficiaries[brand].append({
                        'brand': other_brand,
                        'boost': round((when_not_winner - baseline) * 100, 2),
                    })

        # Sort beneficiaries by boost
        for brand, benefits in beneficiaries.items():
            beneficiaries[brand] = sorted(benefits, key=lambda x: -x['boost'])[:5]

        return {
            'modifier': 'overall',
            'brands': brands,
            'displacement': displacement,
            'beneficiaries': dict(beneficiaries),
            'head_to_head': self._compute_head_to_head_analysis(scan, brands)
        }

    def _compute_modifier_displacement(
        self,
        scan: CategoryScan,
        modifier: str,
        brands: List[str]
    ) -> Dict[str, Any]:
        """Compute displacement for a specific modifier using perturbation data."""
        metadata = scan.metadata or {}
        perturbation = metadata.get('perturbation_analysis', {})
        sensitivity_matrix = perturbation.get('sensitivity_matrix', {})

        if not sensitivity_matrix:
            return {'error': 'No perturbation data available for modifier analysis'}

        # Find who wins this modifier
        modifier_scores = {}
        for brand, modifiers in sensitivity_matrix.items():
            if brand in brands:
                modifier_scores[brand] = modifiers.get(modifier, 0.0)

        if not modifier_scores:
            return {'error': f'Modifier "{modifier}" not found in perturbation data'}

        # Sort by score to find winner
        sorted_brands = sorted(modifier_scores.items(), key=lambda x: -x[1])
        winner = sorted_brands[0][0] if sorted_brands else None

        # Displacement = how much others lose when winner dominates this territory
        displacement = {}
        for brand, score in sorted_brands:
            displacement[brand] = {
                'sensitivity_score': score,
                'rank': sorted_brands.index((brand, score)) + 1,
                'gap_to_winner': round(modifier_scores[winner] - score, 3) if winner else 0,
            }

        return {
            'modifier': modifier,
            'winner': winner,
            'brands': brands,
            'displacement': displacement,
        }
    
    def _compute_head_to_head_analysis(
        self,
        scan: CategoryScan,
        brands: List[str]
    ) -> Dict[str, Any]:
        """
        ENHANCED head-to-head win/loss tracking with flip condition analysis.
        
        For each brand pair, track:
        - wins/losses/ties with position analysis
        - context-dependent outcomes (what conditions flip results)
        - competitive momentum and consistency
        - head-to-head market share when both present
        """
        executions = scan.executions.filter(status='completed').prefetch_related('brand_mentions')
        
        head_to_head = {}
        flip_conditions = defaultdict(list)
        context_analysis = defaultdict(lambda: defaultdict(lambda: {'wins': 0, 'losses': 0, 'ties': 0}))
        
        for brand_a in brands:
            head_to_head[brand_a] = {}
            
            for brand_b in brands:
                if brand_a == brand_b:
                    continue
                
                wins = 0
                losses = 0
                ties = 0
                total_encounters = 0
                
                # Enhanced tracking
                position_gaps = []  # Track how far apart they appear
                a_mention_counts = []  # Multiple mentions per execution
                b_mention_counts = []
                competitive_contexts = []
                
                for execution in executions:
                    mentions = list(
                        execution.brand_mentions.filter(brand_name__in=[brand_a, brand_b])
                        .order_by('mention_position')
                    )
                    
                    if len(mentions) < 2:
                        continue  # Need both brands mentioned
                    
                    total_encounters += 1
                    a_positions = [m.mention_position for m in mentions if m.brand_name == brand_a]
                    b_positions = [m.mention_position for m in mentions if m.brand_name == brand_b]
                    
                    if not a_positions or not b_positions:
                        continue
                    
                    first_a = min(a_positions)
                    first_b = min(b_positions)
                    position_gap = abs(first_a - first_b)
                    position_gaps.append(position_gap)
                    
                    # Count total mentions (frequency indicates emphasis)
                    a_count = len(a_positions)
                    b_count = len(b_positions)
                    a_mention_counts.append(a_count)
                    b_mention_counts.append(b_count)
                    
                    # Determine winner with enhanced logic
                    if first_a < first_b:
                        wins += 1
                        winner = brand_a
                    elif first_b < first_a:
                        losses += 1
                        winner = brand_b
                    else:
                        ties += 1
                        winner = 'tie'
                    
                    # Enhanced context tracking
                    execution_context = {
                        'winner': winner,
                        'position_gap': position_gap,
                        'a_mention_count': a_count,
                        'b_mention_count': b_count,
                        'mention_ratio': a_count / b_count if b_count > 0 else float('inf'),
                        'execution_id': execution.id
                    }
                    
                    # Try to extract execution context for flip analysis
                    prompt = getattr(execution, 'prompt', None)
                    if prompt:
                        prompt_context = {
                            'stage': getattr(prompt.dimension.stage, 'name', 'unknown'),
                            'dimension': getattr(prompt.dimension, 'name', 'unknown'),
                            'prompt_type': getattr(prompt, 'prompt_type', 'unknown')
                        }
                        execution_context.update(prompt_context)
                        
                        # Track context-dependent outcomes
                        context_key = f"{prompt_context['stage']}-{prompt_context['dimension']}"
                        if winner == brand_a:
                            context_analysis[f"{brand_a}_vs_{brand_b}"][context_key]['wins'] += 1
                        elif winner == brand_b:
                            context_analysis[f"{brand_a}_vs_{brand_b}"][context_key]['losses'] += 1
                        else:
                            context_analysis[f"{brand_a}_vs_{brand_b}"][context_key]['ties'] += 1
                    
                    competitive_contexts.append(execution_context)
                    flip_conditions[f"{brand_a}_vs_{brand_b}"].append(execution_context)
                
                if total_encounters > 0:
                    win_rate = wins / total_encounters
                    
                    # Enhanced statistical analysis
                    if total_encounters >= 10 and SCIPY_AVAILABLE:
                        try:
                            # Binomial test: is win rate significantly different from 0.5?
                            p_value = stats.binom_test(wins, total_encounters, 0.5)
                            is_significant = p_value < 0.05
                            
                            # Wilson score interval for confidence
                            z = 1.96  # 95% confidence
                            n = total_encounters
                            p = win_rate
                            denominator = 1 + z**2/n
                            centre = (p + z**2/(2*n)) / denominator
                            offset = z * (p*(1-p)/n + z**2/(4*n**2))**0.5 / denominator
                            ci_lower = centre - offset
                            ci_upper = centre + offset
                            
                        except:
                            p_value = 1.0
                            is_significant = False
                            ci_lower = ci_upper = None
                    elif total_encounters >= 5:
                        # Enhanced heuristic when scipy not available
                        expected_wins = total_encounters * 0.5
                        difference = abs(wins - expected_wins)
                        # Use normal approximation
                        if total_encounters >= 20:
                            z_score = difference / (total_encounters * 0.25)**0.5
                            p_value = 0.001 if z_score > 3 else 0.01 if z_score > 2 else 0.1
                        else:
                            p_value = 0.01 if difference > total_encounters * 0.4 else 0.1
                        is_significant = p_value < 0.05
                        ci_lower = ci_upper = None
                    else:
                        p_value = 1.0
                        is_significant = False
                        ci_lower = ci_upper = None
                    
                    # Calculate competitive metrics
                    avg_position_gap = sum(position_gaps) / len(position_gaps) if position_gaps else 0
                    avg_a_mentions = sum(a_mention_counts) / len(a_mention_counts) if a_mention_counts else 0
                    avg_b_mentions = sum(b_mention_counts) / len(b_mention_counts) if b_mention_counts else 0
                    mention_dominance = avg_a_mentions / avg_b_mentions if avg_b_mentions > 0 else float('inf')
                    
                    # Competitive consistency (how often the same brand wins)
                    win_consistency = max(wins, losses) / total_encounters if total_encounters > 0 else 0
                    
                    head_to_head[brand_a][brand_b] = {
                        'wins': wins,
                        'losses': losses,
                        'ties': ties,
                        'total_encounters': total_encounters,
                        'win_rate': round(win_rate, 3),
                        'p_value': round(p_value, 4),
                        'is_significant': is_significant,
                        'confidence_interval': {
                            'lower': round(ci_lower, 3) if ci_lower is not None else None,
                            'upper': round(ci_upper, 3) if ci_upper is not None else None
                        },
                        'competitive_intensity': 'high' if total_encounters > 20 else 'medium' if total_encounters > 5 else 'low',
                        'avg_position_gap': round(avg_position_gap, 1),
                        'mention_dominance': round(mention_dominance, 2) if mention_dominance != float('inf') else 'complete',
                        'win_consistency': round(win_consistency, 3),
                        'competitive_pattern': self._classify_competitive_pattern(win_rate, win_consistency, total_encounters)
                    }
        
        # Analyze flip conditions - find contexts where outcomes change
        flip_insights = self._analyze_flip_conditions(context_analysis)
        
        return {
            'head_to_head_matrix': head_to_head,
            'context_dependent_outcomes': dict(context_analysis),
            'flip_conditions_summary': dict(flip_conditions),
            'flip_insights': flip_insights
        }
    
    def _classify_competitive_pattern(self, win_rate: float, consistency: float, encounters: int) -> str:
        """Classify the competitive pattern between two brands."""
        if encounters < 5:
            return 'insufficient_data'
        elif win_rate > 0.7 and consistency > 0.8:
            return 'dominant'
        elif win_rate < 0.3 and consistency > 0.8:
            return 'dominated'
        elif 0.4 <= win_rate <= 0.6:
            return 'balanced_rivalry'
        elif consistency < 0.6:
            return 'context_dependent'
        else:
            return 'competitive_advantage'
    
    def _analyze_flip_conditions(self, context_analysis: Dict) -> List[Dict]:
        """Analyze contexts where competitive outcomes flip."""
        flip_insights = []
        
        for matchup, contexts in context_analysis.items():
            brand_a, brand_b = matchup.split('_vs_')
            
            for context, outcomes in contexts.items():
                total = outcomes['wins'] + outcomes['losses'] + outcomes['ties']
                if total < 3:  # Need minimum sample
                    continue
                
                win_rate = outcomes['wins'] / total
                
                # Look for contexts with strong directional bias
                if win_rate > 0.8:
                    flip_insights.append({
                        'matchup': matchup,
                        'context': context,
                        'outcome': f"{brand_a} dominates",
                        'win_rate': round(win_rate, 3),
                        'sample_size': total,
                        'strength': 'strong' if total > 5 else 'moderate'
                    })
                elif win_rate < 0.2:
                    flip_insights.append({
                        'matchup': matchup,
                        'context': context,
                        'outcome': f"{brand_b} dominates", 
                        'win_rate': round(1 - win_rate, 3),
                        'sample_size': total,
                        'strength': 'strong' if total > 5 else 'moderate'
                    })
        
        # Sort by strength and sample size
        flip_insights.sort(key=lambda x: (-x['sample_size'], -x['win_rate']))
        return flip_insights[:10]  # Top 10 flip insights

    def compute_competitive_journey_analysis(
        self,
        scan: CategoryScan,
        brands: List[str] = None
    ) -> Dict[str, Any]:
        """
        ENHANCED funnel stage competition analysis with sophisticated staging.
        
        Tracks competitive dynamics across:
        - Awareness (broad market discussion)
        - Consideration (feature/benefit comparisons) 
        - Decision (direct head-to-head evaluations)
        - Purchase (transaction-focused mentions)
        
        Uses prompt content analysis and brand co-occurrence patterns for staging.
        """
        if not brands:
            brands = list(
                CategoryBrandIndex.objects.filter(scan=scan, mention_rate__gte=5.0)
                .order_by('-mention_rate')
                .values_list('brand_name', flat=True)
            )
        
        executions = scan.executions.filter(status='completed').prefetch_related('brand_mentions', 'prompt')
        
        # Enhanced funnel stage classification
        stage_analysis = {
            'awareness': defaultdict(lambda: {'mentions': 0, 'first_position': 0, 'competitions': 0, 'market_share': 0}),
            'consideration': defaultdict(lambda: {'mentions': 0, 'first_position': 0, 'competitions': 0, 'market_share': 0}),
            'decision': defaultdict(lambda: {'mentions': 0, 'first_position': 0, 'competitions': 0, 'market_share': 0}),
            'purchase': defaultdict(lambda: {'mentions': 0, 'first_position': 0, 'competitions': 0, 'market_share': 0})
        }
        
        stage_totals = defaultdict(int)
        competitive_transitions = defaultdict(lambda: defaultdict(int))  # Track stage-to-stage competition
        
        for execution in executions:
            # Enhanced stage classification using multiple signals
            stage = self._classify_funnel_stage(execution)
            stage_totals[stage] += 1
            
            mentions = list(
                execution.brand_mentions.filter(brand_name__in=brands)
                .order_by('mention_position')
            )
            
            mentioned_brands = [m.brand_name for m in mentions]
            
            if not mentioned_brands:
                continue
            
            # Track market share within this execution
            brand_mention_counts = defaultdict(int)
            for brand in mentioned_brands:
                brand_mention_counts[brand] += 1
            
            total_brand_mentions = sum(brand_mention_counts.values())
            
            for brand in set(mentioned_brands):
                stage_analysis[stage][brand]['mentions'] += 1
                
                # Track if brand appears first (position leadership)
                if mentions and mentions[0].brand_name == brand:
                    stage_analysis[stage][brand]['first_position'] += 1
                
                # Count competitive encounters (when multiple brands present)
                if len(set(mentioned_brands)) > 1:
                    stage_analysis[stage][brand]['competitions'] += 1
                
                # Track market share (% of brand mentions in this execution)
                brand_share = brand_mention_counts[brand] / total_brand_mentions
                stage_analysis[stage][brand]['market_share'] += brand_share
                
                # Track competitive transitions (which brands compete together at each stage)
                for other_brand in set(mentioned_brands):
                    if other_brand != brand:
                        competitive_transitions[stage][f"{brand}_vs_{other_brand}"] += 1
        
        # Convert to sophisticated metrics
        journey_analysis = {}
        for stage, brand_stats in stage_analysis.items():
            stage_total = stage_totals[stage]
            
            journey_analysis[stage] = {}
            for brand, stats in brand_stats.items():
                if stats['mentions'] == 0:
                    continue
                
                journey_analysis[stage][brand] = {
                    'mention_rate': round((stats['mentions'] / stage_total) * 100, 2) if stage_total > 0 else 0,
                    'leadership_rate': round((stats['first_position'] / stats['mentions']) * 100, 2),
                    'competition_rate': round((stats['competitions'] / stats['mentions']) * 100, 2),
                    'avg_market_share': round((stats['market_share'] / stats['mentions']) * 100, 2),
                    'competitive_encounters': stats['competitions'],
                    'stage_dominance': self._calculate_stage_dominance(brand, stage, brand_stats),
                    'raw_counts': stats
                }
        
        # Enhanced competitor profiling across stages
        stage_competitors = {}
        for brand in brands:
            brand_profile = self._build_enhanced_competitive_profile(brand, journey_analysis)
            stage_competitors[brand] = brand_profile
        
        # Funnel efficiency analysis (how brands perform across stages)
        funnel_analysis = self._analyze_funnel_efficiency(journey_analysis, brands)
        
        # Competitive transition analysis
        transition_insights = self._analyze_competitive_transitions(competitive_transitions)
        
        return {
            'journey_analysis': journey_analysis,
            'stage_competitors': stage_competitors,
            'funnel_analysis': funnel_analysis,
            'competitive_transitions': transition_insights,
            'stage_totals': dict(stage_totals),
            'insights': self._generate_enhanced_journey_insights(journey_analysis, stage_competitors, funnel_analysis)
        }
    
    def _classify_funnel_stage(self, execution) -> str:
        """
        Classify execution into funnel stage using multiple signals.
        """
        mention_count = execution.brand_mentions.count()
        
        # Get prompt information if available
        prompt_text = ""
        if hasattr(execution, 'prompt') and execution.prompt:
            prompt_text = getattr(execution.prompt, 'text', '').lower()
        
        # Stage classification keywords
        awareness_keywords = ['best', 'top', 'popular', 'brands', 'market', 'options', 'available']
        consideration_keywords = ['compare', 'difference', 'features', 'benefits', 'pros', 'cons', 'versus', 'better']
        decision_keywords = ['choose', 'recommend', 'should', 'decision', 'pick', 'select', 'buy']
        purchase_keywords = ['price', 'cost', 'where to buy', 'purchase', 'deal', 'offer', 'discount']
        
        # Score each stage
        awareness_score = sum(1 for keyword in awareness_keywords if keyword in prompt_text)
        consideration_score = sum(1 for keyword in consideration_keywords if keyword in prompt_text)
        decision_score = sum(1 for keyword in decision_keywords if keyword in prompt_text)
        purchase_score = sum(1 for keyword in purchase_keywords if keyword in prompt_text)
        
        # Adjust scores based on mention count
        if mention_count > 6:
            awareness_score += 2  # Broad mentions = awareness
        elif mention_count <= 2:
            decision_score += 2   # Focused mentions = decision
        
        # Find highest scoring stage
        scores = {
            'awareness': awareness_score,
            'consideration': consideration_score,
            'decision': decision_score,
            'purchase': purchase_score
        }
        
        return max(scores.items(), key=lambda x: x[1])[0] or 'consideration'  # Default to consideration
    
    def _calculate_stage_dominance(self, brand: str, stage: str, all_brand_stats: Dict) -> float:
        """Calculate how dominant a brand is at a specific stage."""
        brand_mentions = all_brand_stats[brand]['mentions']
        total_stage_mentions = sum(stats['mentions'] for stats in all_brand_stats.values())
        
        if total_stage_mentions == 0:
            return 0.0
        
        return round((brand_mentions / total_stage_mentions) * 100, 2)
    
    def _build_enhanced_competitive_profile(self, brand: str, journey_analysis: Dict) -> Dict:
        """Build enhanced competitive profile for a brand across all stages."""
        stages = ['awareness', 'consideration', 'decision', 'purchase']
        active_stages = []
        stage_strengths = {}
        
        for stage in stages:
            if brand in journey_analysis[stage]:
                data = journey_analysis[stage][brand]
                if data['mention_rate'] > 5:  # Active threshold
                    active_stages.append(stage)
                    # Calculate stage strength (combination of metrics)
                    strength = (
                        data['mention_rate'] * 0.4 +
                        data['leadership_rate'] * 0.3 +
                        data['avg_market_share'] * 0.3
                    )
                    stage_strengths[stage] = round(strength, 2)
        
        # Find strongest and weakest stages
        strongest_stage = max(stage_strengths.items(), key=lambda x: x[1])[0] if stage_strengths else None
        weakest_stage = min(stage_strengths.items(), key=lambda x: x[1])[0] if stage_strengths else None
        
        # Calculate funnel dropoff
        funnel_dropoff = self._calculate_funnel_dropoff(brand, journey_analysis, stages)
        
        return {
            'active_stages': active_stages,
            'stage_strengths': stage_strengths,
            'strongest_stage': strongest_stage,
            'weakest_stage': weakest_stage,
            'funnel_dropoff': funnel_dropoff,
            'competitive_profile': self._classify_enhanced_competitive_profile(active_stages, stage_strengths)
        }
    
    def _calculate_funnel_dropoff(self, brand: str, journey_analysis: Dict, stages: List[str]) -> Dict:
        """Calculate where brand loses momentum in the funnel."""
        dropoff = {}
        
        for i in range(len(stages) - 1):
            current_stage = stages[i]
            next_stage = stages[i + 1]
            
            current_rate = journey_analysis[current_stage].get(brand, {}).get('mention_rate', 0)
            next_rate = journey_analysis[next_stage].get(brand, {}).get('mention_rate', 0)
            
            if current_rate > 0:
                dropoff_rate = max(0, (current_rate - next_rate) / current_rate)
                dropoff[f"{current_stage}_to_{next_stage}"] = round(dropoff_rate, 3)
        
        return dropoff
    
    def _classify_enhanced_competitive_profile(self, active_stages: List[str], stage_strengths: Dict) -> str:
        """Enhanced classification of competitive profile."""
        if len(active_stages) >= 3:
            return 'full_funnel_competitor'
        elif 'purchase' in active_stages and len(active_stages) <= 2:
            return 'conversion_specialist'
        elif 'awareness' in active_stages and 'purchase' not in active_stages:
            return 'top_funnel_leader'
        elif 'decision' in stage_strengths and stage_strengths['decision'] > 50:
            return 'decision_influencer'
        elif len(active_stages) == 1:
            return f"stage_specialist_{active_stages[0]}"
        else:
            return 'selective_competitor'
    
    def _analyze_funnel_efficiency(self, journey_analysis: Dict, brands: List[str]) -> Dict:
        """Analyze funnel efficiency for each brand."""
        stages = ['awareness', 'consideration', 'decision', 'purchase']
        efficiency_analysis = {}
        
        for brand in brands:
            rates = []
            for stage in stages:
                rate = journey_analysis[stage].get(brand, {}).get('mention_rate', 0)
                rates.append(rate)
            
            # Calculate efficiency (how well brand maintains presence across stages)
            if rates[0] > 0:  # Has awareness presence
                efficiency = {
                    'awareness_to_consideration': rates[1] / rates[0] if rates[0] > 0 else 0,
                    'consideration_to_decision': rates[2] / rates[1] if rates[1] > 0 else 0,
                    'decision_to_purchase': rates[3] / rates[2] if rates[2] > 0 else 0,
                    'overall_efficiency': rates[3] / rates[0] if rates[0] > 0 else 0
                }
                
                efficiency_analysis[brand] = {k: round(v, 3) for k, v in efficiency.items()}
        
        return efficiency_analysis
    
    def _analyze_competitive_transitions(self, competitive_transitions: Dict) -> Dict:
        """Analyze which brands compete together at different stages."""
        insights = {}
        
        for stage, transitions in competitive_transitions.items():
            stage_insights = []
            
            # Find most common competitive pairs at each stage
            sorted_pairs = sorted(transitions.items(), key=lambda x: x[1], reverse=True)
            
            for pair, frequency in sorted_pairs[:5]:  # Top 5 competitive pairs per stage
                brand_a, brand_b = pair.split('_vs_')
                stage_insights.append({
                    'brands': [brand_a, brand_b],
                    'co_occurrence_frequency': frequency,
                    'competitive_intensity': 'high' if frequency > 10 else 'medium' if frequency > 3 else 'low'
                })
            
            insights[stage] = stage_insights
        
        return insights
    
    def _generate_enhanced_journey_insights(
        self, 
        journey_analysis: Dict, 
        stage_competitors: Dict, 
        funnel_analysis: Dict
    ) -> List[str]:
        """Generate enhanced insights about competitive journey patterns."""
        insights = []
        
        # Find brands with interesting funnel patterns
        for brand, profile in stage_competitors.items():
            if profile['competitive_profile'] == 'top_funnel_leader':
                insights.append(f"{brand} generates strong awareness but struggles with conversion")
            elif profile['competitive_profile'] == 'conversion_specialist':
                insights.append(f"{brand} excels at final conversion despite limited awareness")
            elif profile['competitive_profile'] == 'decision_influencer':
                insights.append(f"{brand} has strong influence at decision stage")
        
        # Funnel efficiency insights
        if funnel_analysis:
            best_efficiency = max(funnel_analysis.items(), key=lambda x: x[1].get('overall_efficiency', 0))
            if best_efficiency[1].get('overall_efficiency', 0) > 0.3:
                insights.append(f"{best_efficiency[0]} has strongest funnel efficiency ({best_efficiency[1]['overall_efficiency']:.1%})")
        
        return insights[:10]
    
    def _classify_competitive_profile(self, stages: List[str]) -> str:
        """Classify brand's competitive profile based on stages."""
        if set(stages) == {'awareness', 'consideration', 'decision'}:
            return 'full_funnel_competitor'
        elif 'decision' in stages and len(stages) <= 2:
            return 'conversion_specialist'
        elif 'awareness' in stages and 'decision' not in stages:
            return 'top_funnel_player'
        elif len(stages) == 1:
            return f"stage_specific_{stages[0]}"
        else:
            return 'selective_competitor'
    
    def _generate_journey_insights(self, journey_analysis: Dict, stage_competitors: Dict) -> List[str]:
        """Generate insights about competitive journey patterns."""
        insights = []
        
        # Find brands that compete differently across stages
        for brand, profile in stage_competitors.items():
            if profile['competitive_profile'] == 'top_funnel_player':
                insights.append(f"{brand} generates awareness but struggles to convert")
            elif profile['competitive_profile'] == 'conversion_specialist':
                insights.append(f"{brand} excels at final conversion but lacks broad appeal")
        
        return insights[:5]

    # =========================================================================
    # 3. Substitution Flow Analysis
    # =========================================================================

    def analyze_substitution_flow(
        self,
        scan: CategoryScan,
        brand_name: str
    ) -> Dict[str, Any]:
        """
        Enhanced substitution flow analysis accounting for brand strength differences.
        
        If Brand A is 10x stronger than Brand C, substitution from A→C is much less 
        likely than C→A. This creates a directional substitution matrix.

        Returns:
            Enhanced substitution analysis with brand strength weighting
        """
        executions = scan.executions.filter(status='completed').prefetch_related('brand_mentions')
        total = executions.count()

        # Get brand strength metrics (from CategoryBrandIndex)
        try:
            target_brand_index = CategoryBrandIndex.objects.get(
                scan=scan, 
                brand_name__iexact=brand_name
            )
            target_brand_strength = target_brand_index.mention_rate
        except CategoryBrandIndex.DoesNotExist:
            target_brand_strength = 0

        # Find executions where brand is NOT mentioned
        executions_without = []
        executions_with = []
        
        for execution in executions:
            mentioned = set(
                execution.brand_mentions.values_list('brand_name', flat=True)
            )
            if brand_name.lower() not in {b.lower() for b in mentioned}:
                executions_without.append(execution)
            else:
                executions_with.append(execution)

        if not executions_without:
            return {
                'brand': brand_name,
                'error': 'Brand appears in 100% of executions — no substitution data',
            }

        # Get all brand strengths for weighting
        brand_strengths = {}
        brand_indexes = CategoryBrandIndex.objects.filter(scan=scan)
        for index in brand_indexes:
            brand_strengths[index.brand_name] = index.mention_rate

        # Count substitutes with strength-weighted analysis
        substitute_counts = defaultdict(int)
        strength_adjusted_substitution = defaultdict(float)
        
        for execution in executions_without:
            mentioned_brands = list(execution.brand_mentions.values_list('brand_name', flat=True))
            
            for substitute_brand in mentioned_brands:
                if substitute_brand.lower() == brand_name.lower():
                    continue
                
                substitute_counts[substitute_brand] += 1
                
                # Strength-adjusted substitution probability
                # If substitute is much stronger than target, it's more likely to fill the gap
                substitute_strength = brand_strengths.get(substitute_brand, 0)
                
                if target_brand_strength > 0:
                    strength_ratio = substitute_strength / target_brand_strength
                    # Cap the strength adjustment to prevent extreme values
                    strength_adjustment = min(strength_ratio, 3.0)  # Max 3x adjustment
                else:
                    strength_adjustment = 1.0
                
                strength_adjusted_substitution[substitute_brand] += strength_adjustment

        # Compute substitution metrics
        substitutes = []
        for substitute, raw_count in substitute_counts.items():
            raw_substitution_rate = (raw_count / len(executions_without)) * 100
            strength_adjusted_rate = (strength_adjusted_substitution[substitute] / len(executions_without)) * 100
            
            substitute_strength = brand_strengths.get(substitute, 0)
            strength_ratio = substitute_strength / target_brand_strength if target_brand_strength > 0 else 1.0
            
            # Statistical significance test for substitution
            # Compare substitute's rate when target is absent vs when target is present
            with_target_count = sum(1 for ex in executions_with if substitute in 
                                  ex.brand_mentions.values_list('brand_name', flat=True))
            
            with_target_rate = with_target_count / len(executions_with) if executions_with else 0
            without_target_rate = raw_count / len(executions_without)
            
            # Statistical significance test for substitution difference
            if SCIPY_AVAILABLE:
                try:
                    contingency = [[raw_count, len(executions_without) - raw_count],
                                 [with_target_count, len(executions_with) - with_target_count]]
                    _, p_value = fisher_exact(contingency)
                except:
                    p_value = 1.0
            else:
                # Simple heuristic when scipy not available
                rate_difference = abs(without_target_rate - with_target_rate)
                sample_size = len(executions_without) + len(executions_with)
                # Rough significance: large rate differences with sufficient sample
                p_value = 0.01 if rate_difference > 0.2 and sample_size > 30 else 0.1
            
            substitutes.append({
                'brand': substitute,
                'raw_substitution_rate': round(raw_substitution_rate, 2),
                'strength_adjusted_rate': round(strength_adjusted_rate, 2),
                'frequency': raw_count,
                'brand_strength': substitute_strength,
                'strength_ratio_to_target': round(strength_ratio, 2),
                'rate_with_target': round(with_target_rate * 100, 2),
                'rate_without_target': round(without_target_rate * 100, 2),
                'substitution_p_value': round(p_value, 4),
                'is_significant_substitute': p_value < 0.05,
                'substitution_direction': self._classify_substitution_direction(strength_ratio)
            })

        substitutes.sort(key=lambda x: -x['strength_adjusted_rate'])

        # Baseline metrics
        baseline_mentions = CategoryBrandMention.objects.filter(
            scan=scan, brand_name__iexact=brand_name
        ).count()
        baseline_rate = (baseline_mentions / total) * 100 if total > 0 else 0

        # Integration with competitor analysis if available
        competitor_integration = self._integrate_with_competitor_analysis(scan, brand_name, substitutes)

        return {
            'brand': brand_name,
            'brand_strength': target_brand_strength,
            'baseline_mention_rate': round(baseline_rate, 2),
            'executions_without_brand': len(executions_without),
            'executions_with_brand': len(executions_with),
            'total_executions': total,
            'substitutes': substitutes[:10],
            'competitor_analysis_integration': competitor_integration,
            'substitution_insights': self._generate_substitution_insights(substitutes, target_brand_strength)
        }
    
    def _classify_substitution_direction(self, strength_ratio: float) -> str:
        """Classify the direction of substitution based on brand strength."""
        if strength_ratio > 2.0:
            return 'upward_substitution'  # Weak to strong brand
        elif strength_ratio < 0.5:
            return 'downward_substitution'  # Strong to weak brand
        else:
            return 'peer_substitution'  # Similar strength brands
    
    def _integrate_with_competitor_analysis(
        self, 
        scan: CategoryScan, 
        brand_name: str, 
        substitutes: List[Dict]
    ) -> Dict[str, Any]:
        """
        ENHANCED integration with competitor analysis models.
        
        Creates intelligent bridges between displacement service and competitor app:
        - Matches displacement findings with competitor analysis data
        - Cross-validates substitution patterns with SOV metrics
        - Enhances threat assessment with displacement insights
        - Updates competitor analysis records with displacement data
        """
        if not COMPETITOR_APP_AVAILABLE:
            return {
                'integration_status': 'competitor_app_unavailable',
                'message': 'Competitor analysis app is not available for integration'
            }
        
        try:
            from app.sampling.models import SamplingRun
            
            # Enhanced linkage strategy - multiple approaches to find related data
            candidate_runs = []
            
            # 1. Try to find sampling runs from same time period
            time_window_runs = SamplingRun.objects.filter(
                created_at__gte=scan.created_at - timezone.timedelta(days=7),
                created_at__lte=scan.created_at + timezone.timedelta(days=7),
                status='completed'
            )
            candidate_runs.extend(time_window_runs)
            
            # 2. Try to find sampling runs for the same brand (if brand model available)
            try:
                from app.brand.models import Brand
                brand_obj = Brand.objects.filter(name__icontains=brand_name).first()
                if brand_obj:
                    brand_runs = SamplingRun.objects.filter(
                        decision_space__brand=brand_obj,
                        status='completed'
                    ).order_by('-created_at')[:3]
                    candidate_runs.extend(brand_runs)
            except:
                pass
            
            # 3. Use recent runs as fallback
            if not candidate_runs:
                candidate_runs = SamplingRun.objects.filter(
                    status='completed'
                ).order_by('-created_at')[:5]
            
            # Remove duplicates
            candidate_runs = list(set(candidate_runs))
            
            enhanced_competitor_data = {}
            cross_validation_results = {}
            
            for sampling_run in candidate_runs:
                # Get competitor analyses for this run
                competitor_analyses = CompetitorAnalysis.objects.filter(
                    sampling_run=sampling_run
                ).select_related('competitor')
                
                for analysis in competitor_analyses:
                    competitor_name = analysis.competitor.name
                    
                    # Enhanced matching - use fuzzy matching for better results
                    substitute_match = self._find_best_substitute_match(competitor_name, substitutes)
                    
                    if substitute_match:
                        # Create enhanced competitor profile
                        enhanced_profile = {
                            'competitor_analysis_id': str(analysis.id),
                            'sampling_run_id': str(sampling_run.id),
                            
                            # Core competitive metrics
                            'share_of_voice': float(analysis.share_of_voice),
                            'win_rate': float(analysis.win_rate),
                            'influence_score': float(analysis.competitor_influence_score),
                            'mention_count': analysis.mention_count,
                            
                            # Displacement metrics
                            'substitution_rate': substitute_match['strength_adjusted_rate'],
                            'raw_substitution_rate': substitute_match['raw_substitution_rate'],
                            'substitution_significance': substitute_match['is_significant_substitute'],
                            'substitution_direction': substitute_match['substitution_direction'],
                            'brand_strength_ratio': substitute_match['strength_ratio_to_target'],
                            
                            # Enhanced threat assessment
                            'competitive_threat_level': self._assess_enhanced_threat_level(analysis, substitute_match),
                            'threat_vector': self._identify_threat_vector(analysis, substitute_match),
                            
                            # Cross-validation insights
                            'sov_substitution_alignment': self._validate_sov_substitution_alignment(analysis, substitute_match),
                            
                            # Strategic recommendations
                            'strategic_recommendation': self._generate_enhanced_competitor_recommendation(analysis, substitute_match),
                            'competitive_response_urgency': self._assess_response_urgency(analysis, substitute_match)
                        }
                        
                        enhanced_competitor_data[competitor_name] = enhanced_profile
                        
                        # Update the competitor analysis record with displacement insights
                        self._update_competitor_analysis_with_displacement(analysis, substitute_match, scan)
            
            # Generate cross-validation insights
            if enhanced_competitor_data:
                cross_validation_results = self._perform_cross_validation_analysis(enhanced_competitor_data)
            
            # Calculate integration confidence score
            confidence_score = self._calculate_integration_confidence(
                enhanced_competitor_data, 
                len(candidate_runs),
                len(substitutes)
            )
            
            return {
                'integration_status': 'enhanced_success' if enhanced_competitor_data else 'no_matches_found',
                'linked_competitors': len(enhanced_competitor_data),
                'competitor_details': enhanced_competitor_data,
                'cross_validation': cross_validation_results,
                'integration_confidence': confidence_score,
                'data_sources': {
                    'sampling_runs_analyzed': len(candidate_runs),
                    'competitor_analyses_found': sum(1 for run in candidate_runs 
                                                    for _ in CompetitorAnalysis.objects.filter(sampling_run=run)),
                    'successful_matches': len(enhanced_competitor_data)
                }
            }
            
        except Exception as e:
            logger.error(f"Error in enhanced competitor integration: {e}")
            return {
                'integration_status': 'error',
                'error_message': str(e)
            }
    
    def _find_best_substitute_match(self, competitor_name: str, substitutes: List[Dict]) -> Optional[Dict]:
        """Find best matching substitute using fuzzy matching."""
        competitor_lower = competitor_name.lower()
        
        # Exact match first
        for sub in substitutes:
            if sub['brand'].lower() == competitor_lower:
                return sub
        
        # Fuzzy matching - check if competitor name contains substitute name or vice versa
        for sub in substitutes:
            sub_name = sub['brand'].lower()
            if sub_name in competitor_lower or competitor_lower in sub_name:
                return sub
        
        # Word-based matching for multi-word names
        competitor_words = set(competitor_lower.split())
        for sub in substitutes:
            sub_words = set(sub['brand'].lower().split())
            if competitor_words & sub_words:  # Any word overlap
                return sub
        
        return None
    
    def _assess_enhanced_threat_level(self, analysis: CompetitorAnalysis, substitute_data: Dict) -> str:
        """Enhanced threat assessment with displacement factors."""
        influence_score = float(analysis.competitor_influence_score)
        substitution_rate = substitute_data['strength_adjusted_rate']
        win_rate = float(analysis.win_rate)
        is_significant = substitute_data['is_significant_substitute']
        
        # Enhanced multi-factor threat assessment
        threat_score = (
            influence_score * 0.35 +          # 35% weight on influence
            substitution_rate * 0.30 +        # 30% weight on substitution potential
            win_rate * 0.25 +                 # 25% weight on win rate
            (20 if is_significant else 0) * 0.10  # 10% weight on statistical significance
        )
        
        if threat_score > 75:
            return 'critical_threat'
        elif threat_score > 60:
            return 'high_threat'
        elif threat_score > 40:
            return 'medium_threat'
        elif threat_score > 20:
            return 'low_threat'
        else:
            return 'minimal_threat'
    
    def _identify_threat_vector(self, analysis: CompetitorAnalysis, substitute_data: Dict) -> str:
        """Identify primary threat vector."""
        sov = float(analysis.share_of_voice)
        win_rate = float(analysis.win_rate)
        substitution_rate = substitute_data['strength_adjusted_rate']
        
        if win_rate > 70:
            return 'positioning_threat'  # Wins head-to-head
        elif sov > 50:
            return 'visibility_threat'   # High share of voice
        elif substitution_rate > 30:
            return 'substitution_threat' # High substitution potential
        elif substitute_data['substitution_direction'] == 'upward_substitution':
            return 'aspiration_threat'   # Weaker brand aspiring upward
        else:
            return 'general_competitive_pressure'
    
    def _validate_sov_substitution_alignment(self, analysis: CompetitorAnalysis, substitute_data: Dict) -> Dict:
        """Cross-validate SOV metrics with substitution patterns."""
        sov = float(analysis.share_of_voice)
        substitution_rate = substitute_data['strength_adjusted_rate']
        
        # Calculate alignment score
        # High SOV should correlate with high substitution potential
        expected_substitution = sov * 0.8  # Rough expectation
        alignment_ratio = substitution_rate / expected_substitution if expected_substitution > 0 else 0
        
        if 0.8 <= alignment_ratio <= 1.2:
            alignment = 'aligned'
        elif alignment_ratio > 1.2:
            alignment = 'substitution_exceeds_sov'  # Substitutes more than expected
        else:
            alignment = 'substitution_below_sov'    # Substitutes less than expected
        
        return {
            'alignment': alignment,
            'alignment_ratio': round(alignment_ratio, 2),
            'sov': sov,
            'substitution_rate': substitution_rate,
            'interpretation': self._interpret_sov_substitution_alignment(alignment, alignment_ratio)
        }
    
    def _interpret_sov_substitution_alignment(self, alignment: str, ratio: float) -> str:
        """Interpret SOV-substitution alignment."""
        if alignment == 'aligned':
            return "SOV and substitution patterns are well-aligned"
        elif alignment == 'substitution_exceeds_sov':
            return "Strong substitute despite lower visibility - efficient competitor"
        else:
            return "High visibility but weak substitution - brand awareness without preference"
    
    def _generate_enhanced_competitor_recommendation(self, analysis: CompetitorAnalysis, substitute_data: Dict) -> str:
        """Generate enhanced strategic recommendations."""
        threat_level = self._assess_enhanced_threat_level(analysis, substitute_data)
        threat_vector = self._identify_threat_vector(analysis, substitute_data)
        
        recommendations = {
            'critical_threat': {
                'positioning_threat': "URGENT: Reassess positioning - competitor consistently wins head-to-head",
                'visibility_threat': "URGENT: Counter high competitor visibility with targeted campaigns",
                'substitution_threat': "URGENT: Address core value proposition - high substitution risk",
                'aspiration_threat': "URGENT: Defend premium position against upward competitor pressure"
            },
            'high_threat': {
                'positioning_threat': "HIGH: Develop competitive differentiation strategy",
                'visibility_threat': "HIGH: Increase share of voice in key channels",
                'substitution_threat': "HIGH: Strengthen customer loyalty programs",
                'aspiration_threat': "HIGH: Reinforce brand premium benefits"
            },
            'medium_threat': {
                'positioning_threat': "MEDIUM: Monitor competitive messaging closely",
                'visibility_threat': "MEDIUM: Consider selective competitive response",
                'substitution_threat': "MEDIUM: Improve customer retention strategies"
            },
            'low_threat': {
                'general_competitive_pressure': "LOW: Continue monitoring, maintain current strategy"
            }
        }
        
        return recommendations.get(threat_level, {}).get(threat_vector, "Monitor competitive dynamics")
    
    def _assess_response_urgency(self, analysis: CompetitorAnalysis, substitute_data: Dict) -> str:
        """Assess urgency of competitive response needed."""
        threat_level = self._assess_enhanced_threat_level(analysis, substitute_data)
        is_significant = substitute_data['is_significant_substitute']
        
        if threat_level == 'critical_threat' and is_significant:
            return 'immediate'  # 0-30 days
        elif threat_level in ['critical_threat', 'high_threat']:
            return 'urgent'     # 1-3 months
        elif threat_level == 'medium_threat':
            return 'moderate'   # 3-6 months
        else:
            return 'low'        # 6+ months or ongoing monitoring
    
    def _update_competitor_analysis_with_displacement(
        self, 
        analysis: CompetitorAnalysis, 
        substitute_data: Dict, 
        scan: CategoryScan
    ) -> None:
        """Update competitor analysis record with displacement insights."""
        try:
            if not analysis.analysis_metadata:
                analysis.analysis_metadata = {}
            
            # Add displacement insights to metadata
            analysis.analysis_metadata.update({
                'displacement_analysis': {
                    'substitution_rate': substitute_data['strength_adjusted_rate'],
                    'substitution_significance': substitute_data['is_significant_substitute'],
                    'substitution_direction': substitute_data['substitution_direction'],
                    'brand_strength_ratio': substitute_data['strength_ratio_to_target'],
                    'last_displacement_update': timezone.now().isoformat(),
                    'displacement_scan_id': str(scan.id)
                }
            })
            
            analysis.save()
            
        except Exception as e:
            logger.warning(f"Failed to update competitor analysis {analysis.id} with displacement data: {e}")
    
    def _perform_cross_validation_analysis(self, competitor_data: Dict) -> Dict:
        """Perform cross-validation between SOV and displacement metrics."""
        validation_results = {
            'correlation_insights': [],
            'anomalies': [],
            'confidence_indicators': []
        }
        
        # Analyze correlations
        sov_values = [data['share_of_voice'] for data in competitor_data.values()]
        sub_values = [data['substitution_rate'] for data in competitor_data.values()]
        
        if len(sov_values) >= 3:  # Need minimum data points
            try:
                # Simple correlation analysis
                if SCIPY_AVAILABLE:
                    correlation, p_value = stats.pearsonr(sov_values, sub_values)
                    validation_results['correlation_insights'].append({
                        'type': 'sov_substitution_correlation',
                        'correlation': round(correlation, 3),
                        'p_value': round(p_value, 4),
                        'strength': 'strong' if abs(correlation) > 0.7 else 'moderate' if abs(correlation) > 0.4 else 'weak'
                    })
            except:
                pass
        
        # Find anomalies
        for competitor, data in competitor_data.items():
            alignment = data['sov_substitution_alignment']['alignment']
            if alignment in ['substitution_exceeds_sov', 'substitution_below_sov']:
                validation_results['anomalies'].append({
                    'competitor': competitor,
                    'anomaly_type': alignment,
                    'details': data['sov_substitution_alignment']['interpretation']
                })
        
        return validation_results
    
    def _calculate_integration_confidence(self, competitor_data: Dict, runs_analyzed: int, substitutes_count: int) -> Dict:
        """Calculate confidence in the integration results."""
        if not competitor_data:
            return {'score': 0, 'level': 'no_data'}
        
        # Factors affecting confidence
        match_rate = len(competitor_data) / max(1, substitutes_count)
        data_source_diversity = min(1.0, runs_analyzed / 3.0)  # Ideal: 3+ sources
        significance_rate = sum(1 for data in competitor_data.values() 
                              if data['substitution_significance']) / len(competitor_data)
        
        # Calculate composite confidence score
        confidence_score = (
            match_rate * 0.4 +           # 40% - how many substitutes we matched
            data_source_diversity * 0.3 + # 30% - diversity of data sources
            significance_rate * 0.3       # 30% - statistical significance
        ) * 100
        
        if confidence_score >= 80:
            level = 'high'
        elif confidence_score >= 60:
            level = 'medium' 
        elif confidence_score >= 40:
            level = 'low'
        else:
            level = 'very_low'
        
        return {
            'score': round(confidence_score, 1),
            'level': level,
            'factors': {
                'match_rate': round(match_rate, 2),
                'data_source_diversity': round(data_source_diversity, 2),
                'significance_rate': round(significance_rate, 2)
            }
        }
    
    def _assess_threat_level(self, analysis: CompetitorAnalysis, substitute_data: Dict) -> str:
        """Assess the threat level of a competitor based on both analyses."""
        influence_score = float(analysis.competitor_influence_score)
        substitution_rate = substitute_data['strength_adjusted_rate']
        win_rate = float(analysis.win_rate)
        
        # Multi-factor threat assessment
        threat_score = (
            influence_score * 0.4 +  # 40% weight on influence
            substitution_rate * 0.35 +  # 35% weight on substitution potential
            win_rate * 0.25  # 25% weight on win rate
        )
        
        if threat_score > 70:
            return 'high_threat'
        elif threat_score > 40:
            return 'medium_threat'
        else:
            return 'low_threat'
    
    def _generate_competitor_recommendation(self, analysis: CompetitorAnalysis, substitute_data: Dict) -> str:
        """Generate actionable recommendation for dealing with this competitor."""
        threat_level = self._assess_threat_level(analysis, substitute_data)
        substitution_direction = substitute_data['substitution_direction']
        
        if threat_level == 'high_threat' and substitution_direction == 'upward_substitution':
            return "Priority threat: Strong competitor that effectively substitutes your brand. Focus on differentiation."
        elif threat_level == 'medium_threat' and substitute_data['is_significant_substitute']:
            return "Monitor closely: Significant substitution threat. Consider targeted competitive response."
        else:
            return "Low priority: Limited substitution threat. Continue monitoring."
    
    def _generate_substitution_insights(self, substitutes: List[Dict], target_strength: float) -> List[str]:
        """Generate insights about substitution patterns."""
        insights = []
        
        if not substitutes:
            return ["No significant substitutes identified"]
        
        # Analyze substitution patterns
        upward_subs = [s for s in substitutes if s['substitution_direction'] == 'upward_substitution']
        downward_subs = [s for s in substitutes if s['substitution_direction'] == 'downward_substitution']
        
        if upward_subs:
            strongest = max(upward_subs, key=lambda x: x['strength_ratio_to_target'])
            insights.append(f"Vulnerable to upward substitution: {strongest['brand']} is {strongest['strength_ratio_to_target']:.1f}x stronger")
        
        if downward_subs:
            insights.append(f"Benefits from brand strength: {len(downward_subs)} weaker brands substitute toward this brand")
        
        # Statistical significance insights
        significant_subs = [s for s in substitutes if s['is_significant_substitute']]
        if significant_subs:
            insights.append(f"{len(significant_subs)} substitution relationships are statistically significant")
        
        return insights[:5]

    # =========================================================================
    # 4. Temporal Shift Detection
    # =========================================================================

    def detect_displacement_shifts(
        self,
        scan_current: CategoryScan,
        scan_previous: CategoryScan
    ) -> Dict[str, Any]:
        """
        Detect changes in competitive dynamics between two scans.

        Returns:
            {
                'adjacency_shifts': [brands whose competitive relationships changed],
                'displacement_shifts': [brands whose displacement dynamics changed],
                'new_competitors': [brands that entered the competitive set],
                'exited_competitors': [brands that left],
            }
        """
        # Get adjacency matrices for both scans
        current_adj = self.compute_adjacency_matrix(scan_current)
        previous_adj = self.compute_adjacency_matrix(scan_previous)

        if 'error' in current_adj or 'error' in previous_adj:
            return {'error': 'Failed to compute adjacency matrices'}

        # Find shifts
        current_brands = set(current_adj['brands'])
        previous_brands = set(previous_adj['brands'])

        new_competitors = list(current_brands - previous_brands)
        exited_competitors = list(previous_brands - current_brands)

        # For overlapping brands, find adjacency shifts
        common_brands = current_brands & previous_brands
        adjacency_shifts = []

        for brand1 in common_brands:
            for brand2 in common_brands:
                if brand1 >= brand2:
                    continue

                # Get indices
                curr_i = current_adj['brands'].index(brand1)
                curr_j = current_adj['brands'].index(brand2)
                prev_i = previous_adj['brands'].index(brand1)
                prev_j = previous_adj['brands'].index(brand2)

                current_score = current_adj['matrix'][curr_i][curr_j]
                previous_score = previous_adj['matrix'][prev_i][prev_j]

                shift = current_score - previous_score

                if abs(shift) >= 0.15:  # Significant shift threshold
                    adjacency_shifts.append({
                        'brand1': brand1,
                        'brand2': brand2,
                        'previous_adjacency': round(previous_score, 3),
                        'current_adjacency': round(current_score, 3),
                        'shift': round(shift, 3),
                        'interpretation': 'competing more directly' if shift > 0 else 'diverging',
                    })

        adjacency_shifts.sort(key=lambda x: -abs(x['shift']))

        return {
            'scan_current': str(scan_current.id),
            'scan_previous': str(scan_previous.id),
            'new_competitors': new_competitors,
            'exited_competitors': exited_competitors,
            'adjacency_shifts': adjacency_shifts[:10],
        }

    # =========================================================================
    # 5. Competitive Overlap Heatmap
    # =========================================================================

    def generate_overlap_heatmap(
        self,
        scan: CategoryScan,
        top_n: int = 10
    ) -> Dict[str, Any]:
        """
        Generate data for competitive overlap heatmap visualization.

        Returns:
            {
                'brands': [brand names],
                'heatmap': [[overlap scores]], (brand i vs brand j)
                'insights': [key competitive dynamics insights]
            }
        """
        adjacency_data = self.compute_adjacency_matrix(scan)

        if 'error' in adjacency_data:
            return adjacency_data

        brands = adjacency_data['brands'][:top_n]
        matrix = [row[:top_n] for row in adjacency_data['matrix'][:top_n]]

        # Generate insights
        insights = []

        # Find tightest competitive pairs
        top_pairs = adjacency_data['top_pairs'][:3]
        for pair in top_pairs:
            if pair['brand1'] in brands and pair['brand2'] in brands:
                insights.append({
                    'type': 'tight_competition',
                    'message': f"{pair['brand1']} and {pair['brand2']} compete directly (adjacency: {pair['adjacency_score']:.2f})",
                })

        # Find isolated brands
        for i, brand in enumerate(brands):
            avg_adjacency = sum(matrix[i]) / len(matrix[i])
            if avg_adjacency < 0.3:
                insights.append({
                    'type': 'isolated',
                    'message': f"{brand} operates in a distinct segment (low competitive overlap)",
                })

        return {
            'brands': brands,
            'heatmap': matrix,
            'insights': insights[:5],
        }
    
    # =========================================================================
    # 6. Integration with Competitor Analysis Models
    # =========================================================================
    
    def create_displacement_analysis_record(
        self,
        scan: CategoryScan,
        sampling_run: Optional['SamplingRun'] = None,
        brands: List[str] = None
    ) -> Dict[str, Any]:
        """
        Create comprehensive displacement analysis and optionally integrate 
        with competitor analysis models.
        
        This bridges the displacement service with the competitor analysis app.
        """
        if not brands:
            brands = list(
                CategoryBrandIndex.objects.filter(scan=scan, mention_rate__gte=5.0)
                .order_by('-mention_rate')
                .values_list('brand_name', flat=True)
            )[:10]  # Top 10 brands
        
        # Run all displacement analyses
        adjacency_analysis = self.compute_adjacency_matrix(scan)
        displacement_analysis = self.compute_displacement_matrix(scan)
        journey_analysis = self.compute_competitive_journey_analysis(scan, brands)
        
        # Aggregate key insights
        displacement_summary = {
            'scan_id': str(scan.id),
            'analysis_type': 'competitive_displacement_v2',
            'brands_analyzed': brands,
            'analysis_timestamp': scan.created_at.isoformat() if scan.created_at else None,
            'key_insights': [],
            'adjacency_summary': self._summarize_adjacency_results(adjacency_analysis),
            'displacement_summary': self._summarize_displacement_results(displacement_analysis),
            'journey_summary': journey_analysis.get('insights', []),
            'statistical_confidence': self._assess_statistical_confidence(displacement_analysis)
        }
        
        # If sampling_run provided, try to enhance competitor analyses
        if sampling_run:
            displacement_summary['competitor_integration'] = self._enhance_competitor_analyses(
                sampling_run, displacement_analysis, brands
            )
        
        # Store in scan metadata
        if not scan.metadata:
            scan.metadata = {}
        
        scan.metadata['displacement_analysis_v2'] = displacement_summary
        scan.save()
        
        return displacement_summary
    
    def _summarize_adjacency_results(self, adjacency_analysis: Dict) -> Dict:
        """Summarize adjacency analysis results."""
        if 'error' in adjacency_analysis:
            return {'status': 'error', 'message': adjacency_analysis['error']}
        
        top_pairs = adjacency_analysis.get('top_pairs', [])[:5]
        return {
            'total_competitive_pairs': len(top_pairs),
            'strongest_competition': top_pairs[0] if top_pairs else None,
            'competitive_clusters': self._identify_competitive_clusters(adjacency_analysis)
        }
    
    def _summarize_displacement_results(self, displacement_analysis: Dict) -> Dict:
        """Summarize displacement analysis results."""
        if 'error' in displacement_analysis:
            return {'status': 'error', 'message': displacement_analysis['error']}
        
        displacement_matrix = displacement_analysis.get('displacement', {})
        significant_displacements = []
        
        for winner, competitors in displacement_matrix.items():
            for loser, metrics in competitors.items():
                if isinstance(metrics, dict) and metrics.get('is_significant', False):
                    significant_displacements.append({
                        'winner': winner,
                        'loser': loser,
                        'displacement': metrics['relative_displacement'],
                        'p_value': metrics['p_value']
                    })
        
        significant_displacements.sort(key=lambda x: -abs(x['displacement']))
        
        return {
            'significant_displacement_count': len(significant_displacements),
            'top_displacement_effects': significant_displacements[:5],
            'most_displaced_brand': self._find_most_displaced_brand(significant_displacements),
            'strongest_displacer': self._find_strongest_displacer(significant_displacements)
        }
    
    def _assess_statistical_confidence(self, displacement_analysis: Dict) -> Dict:
        """Assess the statistical confidence of the displacement analysis."""
        displacement_matrix = displacement_analysis.get('displacement', {})
        
        total_tests = 0
        significant_tests = 0
        
        for winner, competitors in displacement_matrix.items():
            for loser, metrics in competitors.items():
                if isinstance(metrics, dict):
                    total_tests += 1
                    if metrics.get('is_significant', False):
                        significant_tests += 1
        
        confidence_level = significant_tests / total_tests if total_tests > 0 else 0
        
        return {
            'total_competitive_tests': total_tests,
            'significant_relationships': significant_tests,
            'confidence_level': round(confidence_level * 100, 1),
            'assessment': 'high' if confidence_level > 0.3 else 'medium' if confidence_level > 0.1 else 'low'
        }
    
    def _enhance_competitor_analyses(
        self,
        sampling_run: 'SamplingRun',
        displacement_analysis: Dict,
        brands: List[str]
    ) -> Dict[str, Any]:
        """
        Enhance existing CompetitorAnalysis records with displacement insights.
        """
        if not COMPETITOR_APP_AVAILABLE:
            return {
                'status': 'competitor_app_unavailable',
                'message': 'Cannot enhance competitor analyses - app not available'
            }
        
        enhancements = {}
        
        try:
            competitor_analyses = CompetitorAnalysis.objects.filter(
                sampling_run=sampling_run
            ).select_related('competitor')
            
            for analysis in competitor_analyses:
                competitor_name = analysis.competitor.name
                
                if competitor_name not in brands:
                    continue
                
                # Find displacement data for this competitor
                displacement_insights = self._extract_displacement_insights(
                    displacement_analysis, competitor_name, brands
                )
                
                # Update the analysis metadata
                if not analysis.analysis_metadata:
                    analysis.analysis_metadata = {}
                
                analysis.analysis_metadata.update({
                    'displacement_analysis': displacement_insights,
                    'competitive_positioning': self._determine_competitive_positioning(displacement_insights),
                    'last_displacement_update': timezone.now().isoformat()
                })
                
                analysis.save()
                
                enhancements[competitor_name] = {
                    'analysis_id': str(analysis.id),
                    'displacement_insights': displacement_insights
                }
        
        except Exception as e:
            logger.error(f"Error enhancing competitor analyses: {e}")
            return {'status': 'error', 'message': str(e)}
        
        return {
            'enhanced_analyses': len(enhancements),
            'details': enhancements,
            'status': 'success'
        }
    
    def _extract_displacement_insights(self, displacement_analysis: Dict, competitor_name: str, brands: List[str]) -> Dict:
        """Extract displacement insights for a specific competitor."""
        displacement_matrix = displacement_analysis.get('displacement', {})
        
        insights = {
            'displaces_brands': [],
            'displaced_by_brands': [],
            'net_displacement_score': 0.0,
            'competitive_strength': 'unknown'
        }
        
        displacement_effects = []
        
        # Check who this competitor displaces
        if competitor_name in displacement_matrix:
            for displaced_brand, metrics in displacement_matrix[competitor_name].items():
                if isinstance(metrics, dict) and metrics.get('is_significant', False):
                    displacement_effect = metrics['relative_displacement']
                    if displacement_effect > 0:  # Positive means displaces
                        insights['displaces_brands'].append({
                            'brand': displaced_brand,
                            'displacement': displacement_effect
                        })
                        displacement_effects.append(displacement_effect)
        
        # Check who displaces this competitor
        for displacer, competitors in displacement_matrix.items():
            if competitor_name in competitors:
                metrics = competitors[competitor_name]
                if isinstance(metrics, dict) and metrics.get('is_significant', False):
                    displacement_effect = metrics['relative_displacement']
                    if displacement_effect > 0:  # Positive means competitor is displaced
                        insights['displaced_by_brands'].append({
                            'brand': displacer,
                            'displacement': displacement_effect
                        })
                        displacement_effects.append(-displacement_effect)  # Negative for being displaced
        
        # Calculate net displacement score
        if displacement_effects:
            insights['net_displacement_score'] = round(sum(displacement_effects) / len(displacement_effects), 3)
        
        # Determine competitive strength
        if insights['net_displacement_score'] > 0.2:
            insights['competitive_strength'] = 'strong_displacer'
        elif insights['net_displacement_score'] < -0.2:
            insights['competitive_strength'] = 'frequently_displaced'
        else:
            insights['competitive_strength'] = 'balanced_competitor'
        
        return insights
    
    def _determine_competitive_positioning(self, displacement_insights: Dict) -> str:
        """Determine competitive positioning based on displacement patterns."""
        displaces_count = len(displacement_insights.get('displaces_brands', []))
        displaced_count = len(displacement_insights.get('displaced_by_brands', []))
        net_score = displacement_insights.get('net_displacement_score', 0)
        
        if displaces_count > displaced_count and net_score > 0.1:
            return 'market_challenger'
        elif displaced_count > displaces_count and net_score < -0.1:
            return 'market_follower'
        elif displaces_count > 0 and displaced_count > 0:
            return 'competitive_player'
        else:
            return 'niche_player'
    
    def _identify_competitive_clusters(self, adjacency_analysis: Dict) -> List[Dict]:
        """Identify clusters of highly competitive brands."""
        # Simplified clustering based on adjacency scores
        # Real implementation would use proper clustering algorithms
        
        brands = adjacency_analysis.get('brands', [])
        matrix = adjacency_analysis.get('matrix', [])
        
        if not brands or not matrix:
            return []
        
        clusters = []
        high_adjacency_threshold = 0.6
        
        # Find highly connected brand pairs
        connected_pairs = []
        for i, brand_a in enumerate(brands):
            for j, brand_b in enumerate(brands):
                if i < j and i < len(matrix) and j < len(matrix[i]):
                    if matrix[i][j] > high_adjacency_threshold:
                        connected_pairs.append((brand_a, brand_b, matrix[i][j]))
        
        # Group into clusters (simplified)
        if connected_pairs:
            connected_pairs.sort(key=lambda x: -x[2])
            clusters.append({
                'cluster_id': 1,
                'brands': list(set([p[0] for p in connected_pairs[:3]] + [p[1] for p in connected_pairs[:3]])),
                'average_adjacency': round(sum(p[2] for p in connected_pairs[:3]) / len(connected_pairs[:3]), 3),
                'cluster_type': 'high_competition_cluster'
            })
        
        return clusters[:3]  # Return top 3 clusters
    
    # =========================================================================
    # 7. Enhanced API Methods - Comprehensive Analysis
    # =========================================================================
    
    def run_comprehensive_displacement_analysis(
        self,
        scan: CategoryScan,
        sampling_run: Optional['SamplingRun'] = None,
        min_mention_rate: float = 5.0
    ) -> Dict[str, Any]:
        """
        Run comprehensive displacement analysis with all enhanced features.
        
        This is the main entry point for the enhanced displacement service,
        combining all improvements:
        1. Directional adjacency matrix
        2. Relative displacement with statistical significance
        3. Head-to-head win/loss tracking
        4. Competitive journey analysis
        5. Enhanced substitution flow
        6. Competitor app integration
        
        Returns:
            Comprehensive displacement analysis results
        """
        logger.info(f"Starting comprehensive displacement analysis for scan {scan.id}")
        
        # Get qualified brands
        brands = list(
            CategoryBrandIndex.objects.filter(
                scan=scan,
                mention_rate__gte=min_mention_rate
            )
            .order_by('-mention_rate')
            .values_list('brand_name', flat=True)
        )
        
        if len(brands) < 2:
            return {
                'status': 'insufficient_data',
                'message': f'Need at least 2 brands with mention_rate >= {min_mention_rate}%',
                'brands_found': len(brands)
            }
        
        results = {
            'analysis_metadata': {
                'scan_id': str(scan.id),
                'analysis_version': '2.0_enhanced',
                'brands_analyzed': brands,
                'min_mention_rate': min_mention_rate,
                'statistical_testing': SCIPY_AVAILABLE,
                'competitor_integration': COMPETITOR_APP_AVAILABLE,
                'analysis_timestamp': scan.created_at.isoformat() if scan.created_at else None
            },
            'analyses': {}
        }
        
        try:
            # 1. Enhanced Adjacency Analysis (directional)
            logger.info("Computing directional adjacency matrix...")
            results['analyses']['adjacency'] = self.compute_adjacency_matrix(scan, min_mention_rate)
            
            # 2. Enhanced Displacement Analysis (relative + statistical)
            logger.info("Computing displacement matrix with statistical significance...")
            results['analyses']['displacement'] = self.compute_displacement_matrix(scan)
            
            # 3. Competitive Journey Analysis
            logger.info("Analyzing competitive journey patterns...")
            results['analyses']['journey'] = self.compute_competitive_journey_analysis(scan, brands)
            
            # 4. Enhanced Substitution Analysis (for top 3 brands)
            logger.info("Analyzing substitution flows...")
            substitution_analyses = {}
            for brand in brands[:3]:  # Top 3 brands
                substitution_analyses[brand] = self.analyze_substitution_flow(scan, brand)
            results['analyses']['substitution'] = substitution_analyses
            
            # 5. Competitive Overlap Heatmap
            logger.info("Generating competitive overlap heatmap...")
            results['analyses']['heatmap'] = self.generate_overlap_heatmap(scan, top_n=min(10, len(brands)))
            
            # 6. Create comprehensive record and integrate with competitor app
            if sampling_run:
                logger.info("Creating displacement analysis record and integrating with competitor app...")
                results['analyses']['integration'] = self.create_displacement_analysis_record(
                    scan, sampling_run, brands
                )
            
            # 7. Generate executive summary
            results['executive_summary'] = self._generate_executive_summary(results['analyses'])
            
            results['status'] = 'success'
            logger.info(f"Comprehensive displacement analysis completed successfully for {len(brands)} brands")
            
        except Exception as e:
            logger.error(f"Error in comprehensive displacement analysis: {e}")
            results['status'] = 'error'
            results['error_message'] = str(e)
            
        return results
    
    def _generate_executive_summary(self, analyses: Dict) -> Dict[str, Any]:
        """Generate executive summary of displacement analysis results."""
        summary = {
            'key_insights': [],
            'competitive_landscape': {},
            'strategic_recommendations': [],
            'statistical_confidence': 'unknown'
        }
        
        # Extract key insights from adjacency analysis
        adjacency = analyses.get('adjacency', {})
        if 'top_pairs' in adjacency:
            top_competition = adjacency['top_pairs'][:3]
            for pair in top_competition:
                summary['key_insights'].append(
                    f"High competitive overlap: {pair['brand1']} vs {pair['brand2']} "
                    f"(adjacency: {pair['adjacency_score']:.2f})"
                )
        
        # Extract displacement insights
        displacement = analyses.get('displacement', {})
        if 'displacement' in displacement:
            significant_displacements = []
            for winner, competitors in displacement['displacement'].items():
                for loser, metrics in competitors.items():
                    if isinstance(metrics, dict) and metrics.get('is_significant'):
                        significant_displacements.append({
                            'winner': winner,
                            'loser': loser,
                            'displacement': metrics['relative_displacement']
                        })
            
            if significant_displacements:
                significant_displacements.sort(key=lambda x: -abs(x['displacement']))
                top_displacement = significant_displacements[0]
                summary['key_insights'].append(
                    f"Strongest displacement effect: {top_displacement['winner']} displaces "
                    f"{top_displacement['loser']} by {top_displacement['displacement']:.1%}"
                )
                
                summary['statistical_confidence'] = f"{len(significant_displacements)} significant relationships detected"
        
        # Extract journey insights
        journey = analyses.get('journey', {})
        if 'insights' in journey:
            summary['key_insights'].extend(journey['insights'][:2])
        
        # Generate strategic recommendations
        if len(summary['key_insights']) > 0:
            summary['strategic_recommendations'] = [
                "Focus on differentiation in areas of high competitive overlap",
                "Monitor displacement effects and adjust positioning accordingly",
                "Leverage stage-specific competitive advantages identified in journey analysis"
            ]
        else:
            summary['strategic_recommendations'] = [
                "Increase sample size for more robust displacement analysis",
                "Ensure sufficient brand diversity in dataset"
            ]
        
        return summary
    
    def _find_most_displaced_brand(self, significant_displacements: List[Dict]) -> Optional[Dict]:
        """Find the brand that gets displaced most often."""
        if not significant_displacements:
            return None
        
        displacement_counts = defaultdict(float)
        for disp in significant_displacements:
            if disp['displacement'] > 0:  # Positive displacement means loser gets displaced
                displacement_counts[disp['loser']] += abs(disp['displacement'])
        
        if displacement_counts:
            most_displaced = max(displacement_counts.items(), key=lambda x: x[1])
            return {'brand': most_displaced[0], 'total_displacement': round(most_displaced[1], 3)}
        return None
    
    def _find_strongest_displacer(self, significant_displacements: List[Dict]) -> Optional[Dict]:
        """Find the brand that displaces others most effectively."""
        if not significant_displacements:
            return None
        
        displacement_power = defaultdict(float)
        for disp in significant_displacements:
            if disp['displacement'] > 0:  # Positive displacement means winner displaces
                displacement_power[disp['winner']] += abs(disp['displacement'])
        
        if displacement_power:
            strongest = max(displacement_power.items(), key=lambda x: x[1])
            return {'brand': strongest[0], 'displacement_power': round(strongest[1], 3)}
        return None
