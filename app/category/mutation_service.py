"""
Prompt Mutation Engine — AI visibility optimization testing framework.

Automatically generates prompt variations that test specific hypotheses about
AI visibility. For example:
  - "Does adding 'budget' to the prompt change which brand appears first?"
  - "Does asking in a different language change brand rankings?"
  - "Does requesting a table format versus a list alter share of voice?"

This creates a controlled A/B testing framework for AI brand visibility,
unique in the market. Each mutation experiment runs both original and mutated
prompts in a single CategoryScan, then compares metrics to quantify impact.

Architecture:
  - Mutations are deterministic string transforms (no LLM needed)
  - Experiments reuse the existing scan infrastructure (CategoryScanService)
  - Original vs mutated prompts are distinguished by metadata on CategoryPrompt
  - Temporary CategoryPrompt records (is_active=False) are created for mutations
  - Results are stored in the scan's metadata field
"""

import logging
import re
import uuid
from dataclasses import dataclass, field
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional

from django.utils import timezone

from app.category.models import (
    CategoryBrandIndex,
    CategoryBrandMention,
    CategoryProfile,
    CategoryPrompt,
    CategoryScan,
    CategoryScanExecution,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Mutation type definitions
# ---------------------------------------------------------------------------

MUTATION_TYPES = {
    'price_modifier': {
        'name': 'Price Modifier',
        'description': 'Add budget/premium price context',
        'modifiers': [
            'budget', 'affordable', 'cheap', 'premium',
            'luxury', 'high-end', 'under $20', 'under $50',
        ],
    },
    'audience_modifier': {
        'name': 'Audience Modifier',
        'description': 'Change target audience',
        'modifiers': [
            'for beginners', 'for professionals', 'for students',
            'for seniors', 'for kids', 'for men', 'for women',
        ],
    },
    'geography_modifier': {
        'name': 'Geography Modifier',
        'description': 'Add geographic context',
        'modifiers': [
            'in India', 'in USA', 'in Europe',
            'in UK', 'in Southeast Asia', 'in Middle East',
        ],
    },
    'intent_modifier': {
        'name': 'Intent Modifier',
        'description': 'Change the intent framing',
        'transforms': {
            'positive_to_negative': 'problems with {brand}',
            'recommendation_to_comparison': 'compare {a} vs {b}',
            'general_to_specific': 'best {category} for {specific_use_case}',
        },
    },
    'specificity_modifier': {
        'name': 'Specificity Modifier',
        'description': 'Make prompts more/less specific',
        'modifiers': [
            'with niacinamide', 'with SPF', 'for acne-prone skin',
            'for sensitive skin', 'dermatologist recommended',
            'clinically tested',
        ],
    },
    'format_modifier': {
        'name': 'Format Modifier',
        'description': 'Request different output formats',
        'suffixes': [
            'Give me a ranked list.',
            'Compare them in a table.',
            'What would a dermatologist recommend?',
            'Based on Reddit reviews,',
        ],
    },
}


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------

@dataclass
class MutationExperimentResult:
    """Result of a mutation experiment — structured for API consumption."""

    scan_id: str
    category_name: str
    mutation_type: str
    base_prompt_count: int
    mutation_count: int
    total_prompts: int

    brand_impacts: List[Dict[str, Any]] = field(default_factory=list)

    hypothesis: str = ''
    conclusion: str = ''

    top_gainer: Optional[str] = None
    top_loser: Optional[str] = None

    avg_rank_shift: float = 0.0


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class PromptMutationService:
    """
    Generates prompt mutations and runs controlled experiments to measure
    how different prompt framings affect AI brand visibility.

    Usage:
        service = PromptMutationService()

        # Generate mutations (no execution)
        mutations = service.generate_mutations(category)

        # Run a full experiment (execute + compare)
        result = service.run_mutation_experiment(category, 'price_modifier')

        # Analyse an existing experiment scan
        analysis = service.analyze_experiment(scan, 'price_modifier')
    """

    # ------------------------------------------------------------------
    # PUBLIC: Generate mutations (no execution)
    # ------------------------------------------------------------------

    def generate_mutations(
        self,
        category: CategoryProfile,
        base_prompts: Optional[List[CategoryPrompt]] = None,
        mutation_types: Optional[List[str]] = None,
        max_per_type: int = 5,
    ) -> List[Dict[str, Any]]:
        """
        Generate prompt mutations for a category without executing them.

        Takes a CategoryProfile and optionally specific base prompts (defaults
        to top canonical prompts by confidence_score). For each mutation type,
        generates variations of the base prompts.

        Args:
            category:       CategoryProfile instance.
            base_prompts:   Optional list of CategoryPrompt to mutate.
                            Defaults to top canonical prompts.
            mutation_types: Optional list of mutation type keys to use.
                            Defaults to all types.
            max_per_type:   Maximum mutations per type per base prompt.

        Returns:
            List of mutation dicts, each containing:
                original_prompt, mutated_prompt, mutation_type,
                modifier_applied, hypothesis.
        """
        # Resolve base prompts
        if base_prompts is None:
            base_prompts = list(
                CategoryPrompt.objects.filter(
                    category=category,
                    is_active=True,
                    prompt_role='canonical',
                )
                .order_by('-confidence_score')[:10]
            )

        if not base_prompts:
            logger.warning(
                "No base prompts found for category '%s'. "
                "Falling back to any active prompts.",
                category.name,
            )
            base_prompts = list(
                CategoryPrompt.objects.filter(
                    category=category,
                    is_active=True,
                )
                .order_by('-confidence_score')[:10]
            )

        if not base_prompts:
            raise ValueError(
                f"Category '{category.name}' has no active prompts to mutate."
            )

        # Resolve mutation types
        types_to_use = mutation_types or list(MUTATION_TYPES.keys())
        invalid_types = [t for t in types_to_use if t not in MUTATION_TYPES]
        if invalid_types:
            raise ValueError(
                f"Unknown mutation types: {invalid_types}. "
                f"Valid types: {list(MUTATION_TYPES.keys())}"
            )

        mutations: List[Dict[str, Any]] = []

        for mutation_type in types_to_use:
            type_config = MUTATION_TYPES[mutation_type]

            for prompt in base_prompts:
                type_mutations = self._generate_mutations_for_type(
                    prompt_text=prompt.text,
                    mutation_type=mutation_type,
                    type_config=type_config,
                    category_name=category.name,
                    max_mutations=max_per_type,
                )
                mutations.extend(type_mutations)

        logger.info(
            "Generated %d mutations for category '%s' "
            "(%d base prompts, %d mutation types)",
            len(mutations), category.name,
            len(base_prompts), len(types_to_use),
        )

        return mutations

    # ------------------------------------------------------------------
    # PUBLIC: Run mutation experiment
    # ------------------------------------------------------------------

    def run_mutation_experiment(
        self,
        category: CategoryProfile,
        mutation_type: str,
        base_prompt_ids: Optional[List[int]] = None,
        model: str = 'gpt-4o-mini',
    ) -> MutationExperimentResult:
        """
        Execute a controlled mutation experiment.

        Pipeline:
            1. Select 5-10 base prompts (canonical, high-confidence)
            2. Generate mutations for the specified type
            3. Create temporary CategoryPrompt records (is_active=False)
            4. Create a CategoryScan (scan_type='refresh') with experiment metadata
            5. Run BOTH original and mutated prompts in the same scan
            6. Extract mentions and compute metrics
            7. Analyse results: compare original vs mutated
            8. Store results in the scan's metadata

        Args:
            category:         CategoryProfile instance.
            mutation_type:    Key from MUTATION_TYPES.
            base_prompt_ids:  Optional list of specific CategoryPrompt IDs.
            model:            AI model to use for execution.

        Returns:
            MutationExperimentResult with per-brand impact analysis.
        """
        if mutation_type not in MUTATION_TYPES:
            raise ValueError(
                f"Unknown mutation type '{mutation_type}'. "
                f"Valid types: {list(MUTATION_TYPES.keys())}"
            )

        # -- Step 1: Select base prompts ----------------------------------
        if base_prompt_ids:
            base_prompts = list(
                CategoryPrompt.objects.filter(
                    id__in=base_prompt_ids,
                    category=category,
                    is_active=True,
                )
            )
        else:
            base_prompts = list(
                CategoryPrompt.objects.filter(
                    category=category,
                    is_active=True,
                    prompt_role='canonical',
                )
                .order_by('-confidence_score')[:10]
            )

        if len(base_prompts) < 3:
            # Fall back to any active prompts
            base_prompts = list(
                CategoryPrompt.objects.filter(
                    category=category,
                    is_active=True,
                )
                .order_by('-confidence_score')[:10]
            )

        if not base_prompts:
            raise ValueError(
                f"Category '{category.name}' has no active prompts "
                f"for mutation experiment."
            )

        logger.info(
            "Mutation experiment: category='%s', type='%s', "
            "base_prompts=%d, model='%s'",
            category.name, mutation_type, len(base_prompts), model,
        )

        # -- Step 2: Generate mutations -----------------------------------
        type_config = MUTATION_TYPES[mutation_type]
        all_mutations: List[Dict[str, Any]] = []

        for prompt in base_prompts:
            type_mutations = self._generate_mutations_for_type(
                prompt_text=prompt.text,
                mutation_type=mutation_type,
                type_config=type_config,
                category_name=category.name,
                max_mutations=3,  # controlled experiment: 3 mutations per base
            )
            for m in type_mutations:
                m['base_prompt_id'] = prompt.id
            all_mutations.extend(type_mutations)

        logger.info(
            "Generated %d mutations from %d base prompts",
            len(all_mutations), len(base_prompts),
        )

        # -- Step 3: Create temporary CategoryPrompt records --------------
        mutated_prompt_records = []
        for mutation in all_mutations:
            mutated_prompt = CategoryPrompt(
                category=category,
                text=mutation['mutated_prompt'],
                stage=self._infer_stage_from_base(
                    mutation.get('base_prompt_id'), base_prompts,
                ),
                dimension='Mutation Experiment',
                intent_type='evaluate',
                prompt_role='exploratory',
                source='ai_generated',
                is_active=False,  # temporary — not included in regular scans
                confidence_score=Decimal('0.50'),
                metadata={
                    'is_mutation': True,
                    'mutation_type': mutation_type,
                    'modifier_applied': mutation['modifier_applied'],
                    'original_prompt': mutation['original_prompt'],
                    'original_prompt_id': mutation.get('base_prompt_id'),
                    'hypothesis': mutation['hypothesis'],
                    'experiment_id': str(uuid.uuid4()),
                },
            )
            mutated_prompt_records.append(mutated_prompt)

        CategoryPrompt.objects.bulk_create(mutated_prompt_records)
        logger.info(
            "Created %d temporary mutation prompts", len(mutated_prompt_records),
        )

        # -- Step 4: Create scan with experiment metadata -----------------
        experiment_id = str(uuid.uuid4())
        original_prompt_ids = [p.id for p in base_prompts]
        mutated_prompt_ids = [p.id for p in mutated_prompt_records]

        scan_metadata = {
            'experiment_id': experiment_id,
            'experiment_type': 'mutation',
            'mutation_type': mutation_type,
            'mutation_type_name': type_config['name'],
            'original_prompt_ids': original_prompt_ids,
            'mutated_prompt_ids': mutated_prompt_ids,
            'base_prompt_count': len(base_prompts),
            'mutation_count': len(mutated_prompt_records),
            'model': model,
        }

        scan = CategoryScan.objects.create(
            category=category,
            scan_type='refresh',
            total_prompts=len(base_prompts) + len(mutated_prompt_records),
            model_used=model,
            metadata=scan_metadata,
        )

        # Create execution records for BOTH original and mutated prompts
        all_prompts_for_scan = list(base_prompts) + mutated_prompt_records
        executions = []
        for prompt in all_prompts_for_scan:
            executions.append(
                CategoryScanExecution(
                    scan=scan,
                    prompt=prompt,
                    model=model,
                    temperature=Decimal('0.40'),
                )
            )
        CategoryScanExecution.objects.bulk_create(executions)

        logger.info(
            "Created mutation experiment scan %s: %d total executions "
            "(%d original + %d mutated)",
            scan.id, len(executions), len(base_prompts),
            len(mutated_prompt_records),
        )

        # -- Step 5: Execute the scan (lazy import to avoid circular) -----
        from app.category.scan_service import CategoryScanService

        scan_service = CategoryScanService()

        try:
            scan_service.execute_scan(scan)
        except Exception as exc:
            logger.exception(
                "Mutation experiment scan %s execution failed: %s",
                scan.id, exc,
            )
            scan.mark_failed(f"Execution failed: {exc}")
            return self._build_failed_result(
                scan, category, mutation_type,
                len(base_prompts), len(mutated_prompt_records),
            )

        if scan.status == 'failed':
            return self._build_failed_result(
                scan, category, mutation_type,
                len(base_prompts), len(mutated_prompt_records),
            )

        # -- Step 6: Extract mentions and compute metrics -----------------
        try:
            scan.mark_status('extracting')
            from app.category.extraction_service import CategoryExtractionService
            extractor = CategoryExtractionService()
            extractor.extract_from_scan(scan, use_llm=True)
        except Exception as exc:
            logger.exception(
                "Mutation experiment extraction failed for scan %s: %s",
                scan.id, exc,
            )
            scan.mark_failed(f"Extraction failed: {exc}")

        try:
            scan.mark_status('computing_metrics')
            from app.category.metrics_service import CategoryMetricsService
            metrics_service = CategoryMetricsService()
            metrics_service.compute_metrics(scan)
        except Exception as exc:
            logger.exception(
                "Mutation experiment metrics failed for scan %s: %s",
                scan.id, exc,
            )
            scan.mark_failed(f"Metrics computation failed: {exc}")

        # -- Step 7: Analyse results --------------------------------------
        analysis = self.analyze_experiment(scan, mutation_type)

        # -- Step 8: Store results in scan metadata -----------------------
        scan.metadata['experiment_results'] = {
            'brand_impacts': analysis.brand_impacts,
            'top_gainer': analysis.top_gainer,
            'top_loser': analysis.top_loser,
            'avg_rank_shift': analysis.avg_rank_shift,
            'hypothesis': analysis.hypothesis,
            'conclusion': analysis.conclusion,
        }

        # Mark completed
        brands_discovered = (
            CategoryBrandMention.objects.filter(scan=scan)
            .values('brand_name')
            .distinct()
            .count()
        )
        total_mentions = CategoryBrandMention.objects.filter(scan=scan).count()
        scan.brands_discovered = brands_discovered
        scan.total_mentions = total_mentions
        scan.save(update_fields=[
            'metadata', 'brands_discovered', 'total_mentions', 'updated_at',
        ])
        scan.mark_completed()

        logger.info(
            "Mutation experiment scan %s completed: %d brands impacted, "
            "top_gainer=%s, top_loser=%s, avg_rank_shift=%.2f",
            scan.id, len(analysis.brand_impacts),
            analysis.top_gainer, analysis.top_loser,
            analysis.avg_rank_shift,
        )

        return analysis

    # ------------------------------------------------------------------
    # PUBLIC: Analyse an experiment scan
    # ------------------------------------------------------------------

    def analyze_experiment(
        self,
        scan: CategoryScan,
        mutation_type: str,
    ) -> MutationExperimentResult:
        """
        Compare metrics from original prompts vs mutated prompts within
        the same scan.

        Uses prompt metadata to distinguish original vs mutated executions,
        then computes per-brand deltas for mention rate, average position,
        and other key metrics.

        Args:
            scan:           CategoryScan containing both original and
                            mutated executions.
            mutation_type:  The mutation type key for hypothesis framing.

        Returns:
            MutationExperimentResult with per-brand comparison data.
        """
        category = scan.category

        # Identify original vs mutated executions via prompt metadata
        all_executions = list(
            CategoryScanExecution.objects.filter(
                scan=scan,
                status='completed',
            ).select_related('prompt')
        )

        original_exec_ids = set()
        mutated_exec_ids = set()

        for execution in all_executions:
            prompt_meta = execution.prompt.metadata or {}
            if prompt_meta.get('is_mutation'):
                mutated_exec_ids.add(execution.id)
            else:
                original_exec_ids.add(execution.id)

        # Also try scan metadata for fallback identification
        if not original_exec_ids and not mutated_exec_ids:
            scan_meta = scan.metadata or {}
            original_ids_from_meta = scan_meta.get('original_prompt_ids', [])
            mutated_ids_from_meta = scan_meta.get('mutated_prompt_ids', [])

            for execution in all_executions:
                if execution.prompt_id in original_ids_from_meta:
                    original_exec_ids.add(execution.id)
                elif execution.prompt_id in mutated_ids_from_meta:
                    mutated_exec_ids.add(execution.id)

        original_count = len(original_exec_ids)
        mutated_count = len(mutated_exec_ids)

        logger.info(
            "Analyzing experiment scan %s: %d original, %d mutated executions",
            scan.id, original_count, mutated_count,
        )

        if original_count == 0 or mutated_count == 0:
            logger.warning(
                "Experiment scan %s has no original (%d) or mutated (%d) "
                "executions. Cannot compute comparison.",
                scan.id, original_count, mutated_count,
            )
            return self._build_empty_result(
                scan, category, mutation_type,
                original_count, mutated_count,
            )

        # Load all mentions and group by brand + source (original vs mutated)
        all_mentions = list(
            CategoryBrandMention.objects.filter(scan=scan)
            .select_related('execution')
        )

        # Per-brand metrics for original and mutated sets
        original_brand_data = self._compute_group_metrics(
            all_mentions, original_exec_ids, original_count,
        )
        mutated_brand_data = self._compute_group_metrics(
            all_mentions, mutated_exec_ids, mutated_count,
        )

        # Compute per-brand impact
        all_brands = set(original_brand_data.keys()) | set(mutated_brand_data.keys())
        brand_impacts: List[Dict[str, Any]] = []

        for brand in sorted(all_brands):
            orig = original_brand_data.get(brand, {})
            mut = mutated_brand_data.get(brand, {})

            orig_mr = orig.get('mention_rate', Decimal('0.00'))
            mut_mr = mut.get('mention_rate', Decimal('0.00'))
            orig_pos = orig.get('avg_position', Decimal('0.00'))
            mut_pos = mut.get('avg_position', Decimal('0.00'))

            brand_impacts.append({
                'brand': brand,
                'original_mention_rate': orig_mr,
                'mutated_mention_rate': mut_mr,
                'delta': (mut_mr - orig_mr).quantize(
                    Decimal('0.01'), rounding=ROUND_HALF_UP,
                ),
                'original_avg_position': orig_pos,
                'mutated_avg_position': mut_pos,
                'position_delta': (mut_pos - orig_pos).quantize(
                    Decimal('0.01'), rounding=ROUND_HALF_UP,
                ),
            })

        # Sort by absolute delta descending
        brand_impacts.sort(
            key=lambda x: abs(x['delta']),
            reverse=True,
        )

        # Identify top gainer and loser
        top_gainer = None
        top_loser = None
        if brand_impacts:
            gainers = [b for b in brand_impacts if b['delta'] > 0]
            losers = [b for b in brand_impacts if b['delta'] < 0]
            if gainers:
                top_gainer = max(gainers, key=lambda b: b['delta'])['brand']
            if losers:
                top_loser = min(losers, key=lambda b: b['delta'])['brand']

        # Average rank shift (using position as proxy)
        position_deltas = [
            float(b['position_delta']) for b in brand_impacts
            if b['position_delta'] != 0
        ]
        avg_rank_shift = (
            sum(abs(d) for d in position_deltas) / len(position_deltas)
            if position_deltas else 0.0
        )

        # Build hypothesis and conclusion
        type_config = MUTATION_TYPES.get(mutation_type, {})
        hypothesis = (
            f"Testing whether '{type_config.get('name', mutation_type)}' "
            f"mutations affect brand visibility in "
            f"'{category.name}' category prompts."
        )

        conclusion = self._generate_conclusion(
            mutation_type, brand_impacts, top_gainer, top_loser,
            avg_rank_shift, original_count, mutated_count,
        )

        return MutationExperimentResult(
            scan_id=str(scan.id),
            category_name=category.name,
            mutation_type=mutation_type,
            base_prompt_count=original_count,
            mutation_count=mutated_count,
            total_prompts=original_count + mutated_count,
            brand_impacts=brand_impacts,
            hypothesis=hypothesis,
            conclusion=conclusion,
            top_gainer=top_gainer,
            top_loser=top_loser,
            avg_rank_shift=round(avg_rank_shift, 2),
        )

    # ------------------------------------------------------------------
    # PUBLIC: Experiment history
    # ------------------------------------------------------------------

    def get_experiment_history(
        self,
        category: CategoryProfile,
        limit: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        Return recent mutation experiments for a category.

        Scans with experiment metadata (experiment_type='mutation') are
        returned, most recent first.

        Args:
            category: CategoryProfile instance.
            limit:    Maximum number of experiments to return.

        Returns:
            List of experiment summary dicts.
        """
        scans = (
            CategoryScan.objects.filter(
                category=category,
                metadata__experiment_type='mutation',
            )
            .order_by('-created_at')[:limit]
        )

        history = []
        for scan in scans:
            meta = scan.metadata or {}
            results = meta.get('experiment_results', {})

            history.append({
                'scan_id': str(scan.id),
                'mutation_type': meta.get('mutation_type', 'unknown'),
                'mutation_type_name': meta.get('mutation_type_name', 'Unknown'),
                'status': scan.status,
                'base_prompt_count': meta.get('base_prompt_count', 0),
                'mutation_count': meta.get('mutation_count', 0),
                'brands_discovered': scan.brands_discovered,
                'top_gainer': results.get('top_gainer'),
                'top_loser': results.get('top_loser'),
                'avg_rank_shift': results.get('avg_rank_shift', 0.0),
                'conclusion': results.get('conclusion', ''),
                'created_at': scan.created_at.isoformat(),
                'completed_at': (
                    scan.completed_at.isoformat()
                    if scan.completed_at else None
                ),
            })

        return history

    # ==================================================================
    # INTERNAL: Mutation application methods
    # ==================================================================

    def _generate_mutations_for_type(
        self,
        prompt_text: str,
        mutation_type: str,
        type_config: Dict[str, Any],
        category_name: str,
        max_mutations: int = 5,
    ) -> List[Dict[str, Any]]:
        """
        Generate all mutations for a single prompt given a mutation type.

        Dispatches to the appropriate _apply_* method based on mutation_type.

        Returns:
            List of mutation dicts with original_prompt, mutated_prompt,
            mutation_type, modifier_applied, hypothesis.
        """
        mutations: List[Dict[str, Any]] = []

        if mutation_type == 'intent_modifier':
            # Intent mutations use a different structure (transforms dict)
            transforms = type_config.get('transforms', {})
            for transform_key in list(transforms.keys())[:max_mutations]:
                mutated = self._apply_intent_mutation(
                    prompt_text, transform_key, category_name,
                )
                if mutated and mutated != prompt_text:
                    mutations.append({
                        'original_prompt': prompt_text,
                        'mutated_prompt': mutated,
                        'mutation_type': mutation_type,
                        'modifier_applied': transform_key,
                        'hypothesis': (
                            f"Changing intent to '{transform_key}' "
                            f"may shift brand rankings."
                        ),
                    })

        elif mutation_type == 'format_modifier':
            # Format mutations use suffixes
            suffixes = type_config.get('suffixes', [])
            for suffix in suffixes[:max_mutations]:
                mutated = self._apply_format_mutation(prompt_text, suffix)
                if mutated and mutated != prompt_text:
                    mutations.append({
                        'original_prompt': prompt_text,
                        'mutated_prompt': mutated,
                        'mutation_type': mutation_type,
                        'modifier_applied': suffix,
                        'hypothesis': (
                            f"Requesting format '{suffix}' "
                            f"may change which brands are mentioned."
                        ),
                    })

        else:
            # Standard modifier-based mutations
            modifiers = type_config.get('modifiers', [])
            apply_fn = self._get_apply_function(mutation_type)

            for modifier in modifiers[:max_mutations]:
                mutated = apply_fn(prompt_text, modifier)
                if mutated and mutated != prompt_text:
                    mutations.append({
                        'original_prompt': prompt_text,
                        'mutated_prompt': mutated,
                        'mutation_type': mutation_type,
                        'modifier_applied': modifier,
                        'hypothesis': (
                            f"Adding '{modifier}' may change brand ranking."
                        ),
                    })

        return mutations

    def _get_apply_function(self, mutation_type: str):
        """Return the appropriate mutation application function."""
        dispatch = {
            'price_modifier': self._apply_price_mutation,
            'audience_modifier': self._apply_audience_mutation,
            'geography_modifier': self._apply_geography_mutation,
            'specificity_modifier': self._apply_specificity_mutation,
        }
        return dispatch.get(mutation_type, self._apply_suffix_mutation)

    # ------------------------------------------------------------------
    # Price mutation
    # ------------------------------------------------------------------

    def _apply_price_mutation(self, prompt_text: str, modifier: str) -> str:
        """
        Intelligently insert price modifier into prompt text.

        Examples:
            "Best face moisturizers" + "budget"
                -> "Best budget face moisturizers"
            "What face moisturizer should I buy?" + "under $20"
                -> "What face moisturizer should I buy under $20?"
        """
        text = prompt_text.strip()

        # Dollar-amount modifiers go at the end (before punctuation)
        if modifier.startswith('under $') or modifier.startswith('under '):
            return self._append_before_punctuation(text, modifier)

        # Single-word adjective modifiers: insert after "best"/"top"
        # or before the main noun
        best_pattern = re.compile(
            r'\b(best|top|leading|greatest)\b',
            re.IGNORECASE,
        )
        match = best_pattern.search(text)
        if match:
            insert_pos = match.end()
            return text[:insert_pos] + ' ' + modifier + text[insert_pos:]

        # No "best/top" found — try inserting before the last noun-like word
        # Fallback: append as suffix
        return self._append_before_punctuation(text, modifier)

    # ------------------------------------------------------------------
    # Audience mutation
    # ------------------------------------------------------------------

    def _apply_audience_mutation(self, prompt_text: str, modifier: str) -> str:
        """
        Append audience modifier to prompt.

        Examples:
            "Best face moisturizers" + "for men"
                -> "Best face moisturizers for men"
        """
        return self._append_before_punctuation(prompt_text.strip(), modifier)

    # ------------------------------------------------------------------
    # Geography mutation
    # ------------------------------------------------------------------

    def _apply_geography_mutation(self, prompt_text: str, modifier: str) -> str:
        """
        Add geographic context to prompt.

        If the prompt already contains a geographic reference, replace it.
        Otherwise, append.

        Examples:
            "Best face moisturizers" + "in India"
                -> "Best face moisturizers in India"
            "Best face moisturizers in USA" + "in India"
                -> "Best face moisturizers in India"
        """
        text = prompt_text.strip()

        # Check for existing geographic references and replace
        geo_pattern = re.compile(
            r'\b(in (?:India|USA|US|Europe|UK|Southeast Asia|Middle East|'
            r'Asia|America|Africa|China|Japan|Korea|Brazil|'
            r'Germany|France|Australia|Canada))\b',
            re.IGNORECASE,
        )
        if geo_pattern.search(text):
            return geo_pattern.sub(modifier, text)

        return self._append_before_punctuation(text, modifier)

    # ------------------------------------------------------------------
    # Specificity mutation
    # ------------------------------------------------------------------

    def _apply_specificity_mutation(
        self,
        prompt_text: str,
        modifier: str,
    ) -> str:
        """
        Add specificity modifier to make the prompt more specific.

        Examples:
            "Best face moisturizers" + "with niacinamide"
                -> "Best face moisturizers with niacinamide"
            "Best face moisturizers" + "for acne-prone skin"
                -> "Best face moisturizers for acne-prone skin"
        """
        return self._append_before_punctuation(prompt_text.strip(), modifier)

    # ------------------------------------------------------------------
    # Format mutation
    # ------------------------------------------------------------------

    def _apply_format_mutation(self, prompt_text: str, suffix: str) -> str:
        """
        Append a format instruction to the end of the prompt.

        Examples:
            "Best face moisturizers?" + "Give me a ranked list."
                -> "Best face moisturizers? Give me a ranked list."
        """
        text = prompt_text.strip()
        # Ensure there's a space separator
        if text and not text[-1].isspace():
            text += ' '
        return text + suffix

    # ------------------------------------------------------------------
    # Intent mutation
    # ------------------------------------------------------------------

    def _apply_intent_mutation(
        self,
        prompt_text: str,
        transform_type: str,
        category_name: str,
    ) -> str:
        """
        Transform the intent of the prompt.

        Transforms:
            positive_to_negative: "Best X" -> "Problems with X"
            recommendation_to_comparison:
                "Best X" -> "Compare X brands side by side"
            general_to_specific:
                "Best X" -> "Best X for daily use"

        Args:
            prompt_text:    Original prompt text.
            transform_type: One of the transform keys from intent_modifier.
            category_name:  Category name for template filling.

        Returns:
            Transformed prompt text, or original if transform cannot be applied.
        """
        text = prompt_text.strip()
        category_lower = category_name.lower()

        if transform_type == 'positive_to_negative':
            # "Best X" -> "Problems with X"
            # "Top X" -> "Common complaints about X"
            positive_patterns = [
                (r'\bbest\b', 'problems with'),
                (r'\btop\b', 'issues with'),
                (r'\brecommended\b', 'complaints about'),
                (r'\bgreat\b', 'problems with'),
            ]
            transformed = text
            for pattern, replacement in positive_patterns:
                new_text = re.sub(pattern, replacement, transformed, count=1, flags=re.IGNORECASE)
                if new_text != transformed:
                    return new_text

            # Generic fallback: prepend "Problems with"
            return f"Problems with {category_lower} products"

        elif transform_type == 'recommendation_to_comparison':
            # "Best X" -> "Compare X brands side by side"
            best_match = re.search(r'\bbest\b', text, re.IGNORECASE)
            if best_match:
                return re.sub(
                    r'\bbest\b', 'compare', text,
                    count=1, flags=re.IGNORECASE,
                ) + ' side by side'

            return f"Compare {category_lower} brands side by side"

        elif transform_type == 'general_to_specific':
            # Add a specific use case
            use_cases = [
                'for daily use', 'for sensitive skin',
                'for travel', 'for beginners',
            ]
            # Pick a use case based on text hash for determinism
            use_case = use_cases[hash(text) % len(use_cases)]
            return self._append_before_punctuation(text, use_case)

        return text

    # ------------------------------------------------------------------
    # Suffix mutation (generic fallback)
    # ------------------------------------------------------------------

    def _apply_suffix_mutation(self, prompt_text: str, modifier: str) -> str:
        """Generic fallback: append modifier before trailing punctuation."""
        return self._append_before_punctuation(prompt_text.strip(), modifier)

    # ==================================================================
    # INTERNAL: Analysis helpers
    # ==================================================================

    def _compute_group_metrics(
        self,
        all_mentions: List[CategoryBrandMention],
        execution_ids: set,
        total_executions: int,
    ) -> Dict[str, Dict[str, Any]]:
        """
        Compute per-brand metrics for a subset of executions.

        Filters mentions to only those belonging to the given execution IDs,
        then computes mention_rate and avg_position per brand.

        Args:
            all_mentions:     All CategoryBrandMention records for the scan.
            execution_ids:    Set of execution IDs in this group.
            total_executions: Total number of executions in this group.

        Returns:
            Dict mapping brand_name -> {mention_rate, avg_position, ...}
        """
        if total_executions == 0:
            return {}

        # Filter mentions for this group
        group_mentions = [
            m for m in all_mentions if m.execution_id in execution_ids
        ]

        # Group by brand
        brand_data: Dict[str, List[CategoryBrandMention]] = {}
        for m in group_mentions:
            key = m.brand_name.strip().lower()
            brand_data.setdefault(key, []).append(m)

        # Compute metrics
        brand_metrics: Dict[str, Dict[str, Any]] = {}
        for brand_key, mentions in brand_data.items():
            # Canonical name from first mention
            canonical = mentions[0].brand_name

            # Unique executions where brand appears
            exec_ids = {m.execution_id for m in mentions}
            prompts_appeared = len(exec_ids)

            mention_rate = Decimal(
                str((prompts_appeared / max(total_executions, 1)) * 100)
            ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

            positions = [
                m.mention_position for m in mentions
                if m.mention_position > 0
            ]
            avg_position = Decimal(
                str(sum(positions) / max(len(positions), 1))
            ).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP) if positions else Decimal('0.00')

            brand_metrics[canonical] = {
                'mention_rate': mention_rate,
                'avg_position': avg_position,
                'total_mentions': len(mentions),
                'prompts_appeared': prompts_appeared,
            }

        return brand_metrics

    def _generate_conclusion(
        self,
        mutation_type: str,
        brand_impacts: List[Dict[str, Any]],
        top_gainer: Optional[str],
        top_loser: Optional[str],
        avg_rank_shift: float,
        original_count: int,
        mutated_count: int,
    ) -> str:
        """
        Generate a human-readable conclusion from experiment results.

        Uses template-based generation (no LLM) for consistency and speed.
        """
        type_config = MUTATION_TYPES.get(mutation_type, {})
        type_name = type_config.get('name', mutation_type)

        if not brand_impacts:
            return (
                f"The '{type_name}' mutation experiment yielded no "
                f"measurable brand impacts. This may indicate insufficient "
                f"data or that the mutation type has no effect on this category."
            )

        # Count significant impacts (delta > 5%)
        significant = [
            b for b in brand_impacts
            if abs(b['delta']) > Decimal('5.00')
        ]

        if not significant:
            return (
                f"The '{type_name}' mutation had minimal impact on brand "
                f"visibility across {len(brand_impacts)} brands. "
                f"Average position shift: {avg_rank_shift:.1f}. "
                f"This suggests brand rankings are relatively stable "
                f"when {type_name.lower()} context is added."
            )

        parts = [
            f"The '{type_name}' mutation significantly affected "
            f"{len(significant)} of {len(brand_impacts)} brands "
            f"(based on {original_count} original and {mutated_count} "
            f"mutated prompts)."
        ]

        if top_gainer:
            gainer_data = next(
                (b for b in brand_impacts if b['brand'] == top_gainer), None,
            )
            if gainer_data:
                parts.append(
                    f"Top gainer: {top_gainer} "
                    f"(+{gainer_data['delta']}% mention rate)."
                )

        if top_loser:
            loser_data = next(
                (b for b in brand_impacts if b['brand'] == top_loser), None,
            )
            if loser_data:
                parts.append(
                    f"Top loser: {top_loser} "
                    f"({loser_data['delta']}% mention rate)."
                )

        parts.append(
            f"Average position shift: {avg_rank_shift:.1f}."
        )

        return ' '.join(parts)

    # ==================================================================
    # INTERNAL: Helper methods
    # ==================================================================

    @staticmethod
    def _append_before_punctuation(text: str, addition: str) -> str:
        """
        Append text before trailing punctuation.

        "What should I buy?" + "for men" -> "What should I buy for men?"
        "Best moisturizers" + "budget" -> "Best moisturizers budget"
        """
        text = text.strip()
        if not text:
            return addition

        # Check for trailing punctuation
        trailing = ''
        while text and text[-1] in '.?!;:':
            trailing = text[-1] + trailing
            text = text[:-1]

        text = text.rstrip()
        result = f"{text} {addition}"
        if trailing:
            result += trailing

        return result

    @staticmethod
    def _infer_stage_from_base(
        base_prompt_id: Optional[int],
        base_prompts: List[CategoryPrompt],
    ) -> str:
        """Infer the stage for a mutation from its base prompt."""
        if base_prompt_id:
            for p in base_prompts:
                if p.id == base_prompt_id:
                    return p.stage
        # Default to consideration (middle-of-funnel)
        return 'consideration'

    @staticmethod
    def _build_failed_result(
        scan: CategoryScan,
        category: CategoryProfile,
        mutation_type: str,
        base_count: int,
        mutation_count: int,
    ) -> MutationExperimentResult:
        """Build a result for a failed experiment."""
        return MutationExperimentResult(
            scan_id=str(scan.id),
            category_name=category.name,
            mutation_type=mutation_type,
            base_prompt_count=base_count,
            mutation_count=mutation_count,
            total_prompts=base_count + mutation_count,
            hypothesis=f"Experiment failed for '{mutation_type}' mutation.",
            conclusion=(
                f"The experiment failed during execution. "
                f"Error: {scan.error_message or 'Unknown error'}"
            ),
        )

    @staticmethod
    def _build_empty_result(
        scan: CategoryScan,
        category: CategoryProfile,
        mutation_type: str,
        original_count: int,
        mutated_count: int,
    ) -> MutationExperimentResult:
        """Build a result when analysis cannot be performed."""
        return MutationExperimentResult(
            scan_id=str(scan.id),
            category_name=category.name,
            mutation_type=mutation_type,
            base_prompt_count=original_count,
            mutation_count=mutated_count,
            total_prompts=original_count + mutated_count,
            hypothesis=(
                f"Cannot analyze '{mutation_type}' experiment: "
                f"insufficient data."
            ),
            conclusion=(
                f"Experiment had {original_count} original and "
                f"{mutated_count} mutated executions, but analysis requires "
                f"both groups to have completed executions."
            ),
        )
