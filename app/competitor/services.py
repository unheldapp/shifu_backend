"""
Competitor Analysis Service

Cost-effective competitor analysis by analyzing existing AI responses.
No new API calls - reuses data from generic prompt executions.

Analyzes:
- Share of voice (mention frequency)
- Ranking/positioning (who appears first)
- Win/loss rates
- Influence scores
- Stage/dimension breakdown
"""
import re
import logging
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, List, Any, Optional, Tuple
from django.db import transaction
from django.utils import timezone

from app.sampling.models import SamplingRun, SamplingPromptExecution
from app.decisionspace.models import CompetitorContext, DecisionSpace
from app.brand.models import Brand
from app.framing.models import DecisionSignal
from .models import CompetitorAnalysis

logger = logging.getLogger(__name__)


class CompetitorAnalysisService:
    """
    Analyzes existing AI responses to extract competitor metrics.
    Uses text analysis - no expensive AI calls.
    """

    # Context window for extracting mentions (characters before/after)
    CONTEXT_WINDOW = 100

    @staticmethod
    def _name_pattern(name: str) -> re.Pattern:
        """
        Build a regex pattern for matching a brand/competitor name.

        Handles special characters (AT&T, 3M, C++) by using lookaround
        word-boundary assertions that work for names starting/ending with
        non-word characters.
        """
        escaped = re.escape(name)
        # Use lookarounds: preceded by start-of-string or non-alphanumeric,
        # followed by end-of-string or non-alphanumeric.
        return re.compile(
            rf'(?<![a-zA-Z0-9]){escaped}(?![a-zA-Z0-9])',
            re.IGNORECASE,
        )
    
    def analyze_sampling_run(
        self,
        sampling_run: SamplingRun,
        brand: Optional[Brand] = None,
        verbose: bool = False
    ) -> Dict[str, Any]:
        """
        Analyze all competitors for a sampling run.
        
        Args:
            sampling_run: The sampling run to analyze
            brand: Optional brand (defaults to decision_space.brand)
            verbose: Print progress
            
        Returns:
            Dict with analysis summary
        """
        if verbose:
            logger.info(f"Analyzing competitors for run {sampling_run.id}")
        
        # Get brand and decision space
        decision_space = sampling_run.decision_space
        if not brand:
            brand = decision_space.brand
        
        # Get all competitors for this decision space
        competitors = CompetitorContext.objects.filter(decision_space=decision_space)
        if not competitors.exists():
            return {
                'status': 'no_competitors',
                'message': 'No competitors defined for this decision space',
                'analyses_created': 0
            }
        
        # Get all completed executions across all prompt types.
        # Competitors are most often mentioned in brand_aware and brand_specific
        # responses where the LLM discusses the market context.
        executions = SamplingPromptExecution.objects.filter(
            sampling_run=sampling_run,
            status='completed',
            response_text__isnull=False
        ).exclude(response_text='').select_related(
            'prompt__dimension__stage'
        )

        total_responses = executions.count()
        if total_responses == 0:
            return {
                'status': 'no_responses',
                'message': 'No completed prompt responses found',
                'analyses_created': 0
            }
        
        if verbose:
            logger.info(f"Analyzing {total_responses} responses for {competitors.count()} competitors")
        
        # Build competitor name variations (for better matching)
        competitor_names = {}
        for comp in competitors:
            names = self._get_competitor_name_variations(comp.name)
            competitor_names[comp.id] = {
                'competitor': comp,
                'names': names,
                'primary_name': comp.name
            }
        
        # Get brand name variations (including aliases for fuzzy matching)
        brand_names = self._get_brand_name_variations(brand.name)
        if brand.metadata and isinstance(brand.metadata, dict):
            for alias in brand.metadata.get('aliases', []):
                brand_names.extend(self._get_brand_name_variations(alias))
        
        # Analyze each competitor
        analyses_created = 0
        with transaction.atomic():
            for comp_id, comp_data in competitor_names.items():
                competitor = comp_data['competitor']
                
                # Check if analysis already exists
                existing = CompetitorAnalysis.objects.filter(
                    sampling_run=sampling_run,
                    competitor=competitor
                ).first()
                
                if existing:
                    # Update existing analysis
                    analysis = self._analyze_competitor(
                        competitor=competitor,
                        competitor_names=comp_data['names'],
                        brand=brand,
                        brand_names=brand_names,
                        executions=executions,
                        total_responses=total_responses,
                        decision_space=decision_space,
                        sampling_run=sampling_run,
                        existing_analysis=existing
                    )
                    analyses_created += 1
                else:
                    # Create new analysis
                    analysis = self._analyze_competitor(
                        competitor=competitor,
                        competitor_names=comp_data['names'],
                        brand=brand,
                        brand_names=brand_names,
                        executions=executions,
                        total_responses=total_responses,
                        decision_space=decision_space,
                        sampling_run=sampling_run
                    )
                    analyses_created += 1
                
                if verbose:
                    logger.info(f"  ✓ {competitor.name}: {analysis.mention_count}/{total_responses} mentions, "
                              f"SOV: {analysis.share_of_voice}%, Win Rate: {analysis.win_rate}%")
        
        return {
            'status': 'success',
            'analyses_created': analyses_created,
            'total_responses': total_responses,
            'competitors_analyzed': competitors.count()
        }
    
    def _analyze_competitor(
        self,
        competitor: CompetitorContext,
        competitor_names: List[str],
        brand: Brand,
        brand_names: List[str],
        executions: List[SamplingPromptExecution],
        total_responses: int,
        decision_space: DecisionSpace,
        sampling_run: SamplingRun,
        existing_analysis: Optional[CompetitorAnalysis] = None
    ) -> CompetitorAnalysis:
        """
        Analyze a single competitor across all responses.
        """
        # Initialize counters
        mention_count = 0
        ranked_above = 0
        ranked_below = 0
        positive_mentions = 0
        neutral_mentions = 0
        negative_mentions = 0
        
        stage_stats = defaultdict(lambda: {'mentions': 0, 'ranked_above': 0, 'ranked_below': 0})
        dimension_stats = defaultdict(lambda: {'mentions': 0})
        
        sample_mentions = []
        
        # Analyze each response
        for execution in executions:
            response_text = execution.response_text.lower()
            prompt = execution.prompt
            stage_name = prompt.dimension.stage.name
            dimension_name = prompt.dimension.name
            
            # Check if competitor is mentioned
            competitor_mentioned = False
            competitor_positions = []
            
            for comp_name in competitor_names:
                pat = self._name_pattern(comp_name)
                matches = list(pat.finditer(response_text))
                if matches:
                    competitor_mentioned = True
                    competitor_positions.extend([m.start() for m in matches])
            
            if not competitor_mentioned:
                continue

            # Competitor is mentioned
            mention_count += 1
            stage_stats[stage_name]['mentions'] += 1
            dimension_stats[dimension_name]['mentions'] += 1

            # Check ranking (who appears first - brand or competitor)
            brand_positions = []
            for brand_name in brand_names:
                pat = self._name_pattern(brand_name)
                matches = list(pat.finditer(response_text))
                brand_positions.extend([m.start() for m in matches])

            if brand_positions:
                first_competitor_pos = min(competitor_positions)
                first_brand_pos = min(brand_positions)

                if first_competitor_pos < first_brand_pos:
                    ranked_above += 1
                    stage_stats[stage_name]['ranked_above'] += 1
                else:
                    ranked_below += 1
                    stage_stats[stage_name]['ranked_below'] += 1
            else:
                # Brand is NOT mentioned but competitor IS → competitor wins
                ranked_above += 1
                stage_stats[stage_name]['ranked_above'] += 1
            
            # Analyze framing (simple sentiment analysis)
            framing = self._analyze_framing(response_text, competitor_positions[0])
            if framing == 'positive':
                positive_mentions += 1
            elif framing == 'negative':
                negative_mentions += 1
            else:
                neutral_mentions += 1
            
            # Collect sample mentions (first 5)
            if len(sample_mentions) < 5:
                context = self._extract_context(response_text, competitor_positions[0])
                sample_mentions.append({
                    'prompt_text': prompt.text[:100],
                    'context': context,
                    'stage': stage_name,
                    'dimension': dimension_name
                })
        
        # Calculate metrics
        share_of_voice = (Decimal(mention_count) / Decimal(total_responses)) * Decimal('100.00')
        
        total_ranked = ranked_above + ranked_below
        win_rate = Decimal('0.00')
        if total_ranked > 0:
            win_rate = (Decimal(ranked_above) / Decimal(total_ranked)) * Decimal('100.00')
        
        # Calculate influence score (weighted combination)
        influence_score = self._calculate_influence_score(
            share_of_voice=share_of_voice,
            win_rate=win_rate,
            mention_count=mention_count,
            positive_ratio=Decimal(positive_mentions) / Decimal(mention_count) if mention_count > 0 else Decimal('0.00')
        )
        
        # Build stage breakdown
        stage_breakdown = {}
        for stage_name, stats in stage_stats.items():
            stage_mentions = stats['mentions']
            stage_total = executions.filter(prompt__dimension__stage__name=stage_name).count()
            stage_sov = (Decimal(stage_mentions) / Decimal(stage_total)) * Decimal('100.00') if stage_total > 0 else Decimal('0.00')
            
            stage_ranked = stats['ranked_above'] + stats['ranked_below']
            stage_win_rate = (Decimal(stats['ranked_above']) / Decimal(stage_ranked)) * Decimal('100.00') if stage_ranked > 0 else Decimal('0.00')
            
            stage_breakdown[stage_name] = {
                'mention_count': stage_mentions,
                'share_of_voice': float(stage_sov),
                'win_rate': float(stage_win_rate),
                'ranked_above': stats['ranked_above'],
                'ranked_below': stats['ranked_below']
            }
        
        # Build dimension breakdown
        dimension_breakdown = {}
        for dim_name, stats in dimension_stats.items():
            dim_mentions = stats['mentions']
            dim_total = executions.filter(prompt__dimension__name=dim_name).count()
            dim_sov = (Decimal(dim_mentions) / Decimal(dim_total)) * Decimal('100.00') if dim_total > 0 else Decimal('0.00')
            
            dimension_breakdown[dim_name] = {
                'mention_count': dim_mentions,
                'share_of_voice': float(dim_sov)
            }
        
        # Create or update analysis
        if existing_analysis:
            analysis = existing_analysis
            analysis.updated_at = timezone.now()
        else:
            analysis = CompetitorAnalysis(
                sampling_run=sampling_run,
                competitor=competitor,
                brand=brand,
                decision_space=decision_space
            )
        
        # Update fields
        analysis.mention_count = mention_count
        analysis.total_responses = total_responses
        analysis.share_of_voice = share_of_voice.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        analysis.ranked_above_brand = ranked_above
        analysis.ranked_below_brand = ranked_below
        analysis.win_rate = win_rate.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        analysis.positive_mentions = positive_mentions
        analysis.neutral_mentions = neutral_mentions
        analysis.negative_mentions = negative_mentions
        analysis.competitor_influence_score = influence_score.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
        analysis.stage_breakdown = stage_breakdown
        analysis.dimension_breakdown = dimension_breakdown
        analysis.sample_mentions = sample_mentions[:5]  # Keep top 5
        analysis.analysis_metadata = {
            'analysis_method': 'text_analysis',
            'analyzed_at': timezone.now().isoformat(),
            'total_responses_analyzed': total_responses
        }
        
        analysis.save()
        
        return analysis
    
    def _get_competitor_name_variations(self, name: str) -> List[str]:
        """
        Get variations of competitor name for better matching.

        Handles:
          - Parenthetical qualifiers: "Amul (GCMMF)" → "Amul", "GCMMF"
          - Slash-separated names: "MilkBasket / BBDaily" → "MilkBasket", "BBDaily"
          - Corporate suffixes (Inc, Ltd, LLC, Corp, etc.)
          - Acronyms for multi-word names (2+ words)
          - Common short-form names (e.g. "Johnson & Johnson" → "J&J")
          - Names with special chars (AT&T, 3M stay as-is)
        """
        variations = {name, name.lower()}

        # Strip parenthetical qualifiers: "Amul (GCMMF)" → "Amul" + "GCMMF"
        paren_match = re.match(r'^(.+?)\s*\(([^)]+)\)\s*$', name)
        if paren_match:
            base_before_paren = paren_match.group(1).strip()
            inside_paren = paren_match.group(2).strip()
            variations.add(base_before_paren)
            variations.add(base_before_paren.lower())
            if len(inside_paren) >= 2:
                variations.add(inside_paren)
                variations.add(inside_paren.lower())
            name = base_before_paren  # use stripped name for further processing

        # Handle slash-separated names: "MilkBasket / BBDaily"
        if '/' in name:
            for part in name.split('/'):
                part = part.strip()
                if len(part) >= 2:
                    variations.add(part)
                    variations.add(part.lower())

        # Strip common corporate suffixes
        suffixes = [
            ' incorporated', ' inc.', ' inc', ' limited', ' ltd.', ' ltd',
            ' llc', ' corp.', ' corp', ' corporation', ' co.', ' co',
            ' group', ' holdings', ' technologies', ' technology',
        ]
        base_name = name
        for suffix in suffixes:
            if name.lower().endswith(suffix):
                base_name = name[:-len(suffix)].strip()
                variations.add(base_name)
                variations.add(base_name.lower())
                break

        # Acronym: for 2+ word names, build from first letters
        # Only add if 3+ chars to avoid false positives like "HF"
        words = base_name.split()
        if len(words) >= 2:
            acronym = ''.join(w[0].upper() for w in words if w and w[0].isalpha())
            if len(acronym) >= 3:
                variations.add(acronym)

        # Handle "&" names: "Johnson & Johnson" → "J&J"
        if '&' in base_name:
            parts = [p.strip() for p in base_name.split('&') if p.strip()]
            if len(parts) == 2:
                short = f"{parts[0][0]}&{parts[1][0]}"
                variations.add(short.upper())

        return list(variations)
    
    def _get_brand_name_variations(self, name: str) -> List[str]:
        """Get variations of brand name for better matching."""
        return self._get_competitor_name_variations(name)
    
    def _analyze_framing(self, response_text: str, mention_position: int) -> str:
        """
        Simple framing analysis around competitor mention.
        Uses word-boundary matching to avoid false positives
        (e.g. "best" matching inside "bestow").

        Returns: 'positive', 'neutral', or 'negative'
        """
        from app.shared.sentiment import POSITIVE_WORDS, NEGATIVE_WORDS

        start = max(0, mention_position - 200)
        end = min(len(response_text), mention_position + 200)
        context = response_text[start:end].lower()

        # Tokenize context into words for accurate matching
        context_words = set(re.findall(r'[a-z]+', context))

        # Multi-word entries in the shared sets won't match single tokens,
        # so intersection naturally filters to single-word entries.
        positive_count = len(context_words & POSITIVE_WORDS)
        negative_count = len(context_words & NEGATIVE_WORDS)

        if positive_count > negative_count:
            return 'positive'
        elif negative_count > positive_count:
            return 'negative'
        return 'neutral'
    
    def _extract_context(self, text: str, position: int) -> str:
        """Extract context around a position in text."""
        start = max(0, position - self.CONTEXT_WINDOW)
        end = min(len(text), position + self.CONTEXT_WINDOW)
        return text[start:end].strip()
    
    def _calculate_influence_score(
        self,
        share_of_voice: Decimal,
        win_rate: Decimal,
        mention_count: int,
        positive_ratio: Decimal
    ) -> Decimal:
        """
        Calculate competitor influence score (0-100).

        Weighted formula (proportional, no step-function jumps):
          50% share of voice  (0-100 → 0-50)
          25% win rate         (0-100 → 0-25)
          15% positive ratio   (0-1   → 0-15)
          10% mention volume   (capped contribution → 0-10)
        """
        sov_component = share_of_voice * Decimal('0.50')
        win_component = win_rate * Decimal('0.25')
        pos_component = positive_ratio * Decimal('15.00')
        # Volume: logarithmic contribution, cap at 10 mentions → full 10 pts
        vol_ratio = min(Decimal(mention_count) / Decimal('10'), Decimal('1'))
        vol_component = vol_ratio * Decimal('10.00')

        score = sov_component + win_component + pos_component + vol_component
        return min(score, Decimal('100.00'))
    
    def _compute_brand_sov_text_match(
        self,
        sampling_run: SamplingRun,
        brand: Brand,
        total_responses: int,
    ) -> Decimal:
        """
        Compute brand SOV using the same text-matching methodology as
        competitor SOV, so the comparison is apples-to-apples.
        """
        if total_responses == 0:
            return Decimal('0.00')

        executions = SamplingPromptExecution.objects.filter(
            sampling_run=sampling_run,
            status='completed',
            response_text__isnull=False,
        ).exclude(response_text='')

        actual_total = executions.count()
        if actual_total == 0:
            return Decimal('0.00')

        brand_names = self._get_brand_name_variations(brand.name)
        patterns = [self._name_pattern(n) for n in brand_names]

        mentioned = 0
        for ex in executions.only('response_text'):
            text = ex.response_text.lower()
            if any(p.search(text) for p in patterns):
                mentioned += 1

        sov = (Decimal(mentioned) / Decimal(actual_total)) * Decimal('100.00')
        return sov.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)

    def get_competitor_summary(
        self,
        sampling_run: SamplingRun,
        brand: Optional[Brand] = None
    ) -> Dict[str, Any]:
        """
        Get summary of all competitor analyses for a sampling run.
        """
        if not brand:
            brand = sampling_run.decision_space.brand
        
        analyses = CompetitorAnalysis.objects.filter(
            sampling_run=sampling_run,
            brand=brand
        ).select_related('competitor').order_by('-competitor_influence_score')

        # Get brand's own share of voice using the same text-matching
        # methodology as competitor SOV for a fair comparison
        total_responses = analyses.first().total_responses if analyses.exists() else 0
        brand_sov = self._compute_brand_sov_text_match(sampling_run, brand, total_responses)
        
        competitor_list = []
        for analysis in analyses:
            competitor_list.append({
                'competitor_id': str(analysis.competitor.id),
                'competitor_name': analysis.competitor.name,
                'competitor_type': analysis.competitor.competitor_type,
                'share_of_voice': float(analysis.share_of_voice),
                'influence_score': float(analysis.competitor_influence_score),
                'win_rate': float(analysis.win_rate),
                'mention_count': analysis.mention_count,
                'ranked_above_brand': analysis.ranked_above_brand,
                'ranked_below_brand': analysis.ranked_below_brand,
                'positive_mentions': analysis.positive_mentions,
                'neutral_mentions': analysis.neutral_mentions,
                'negative_mentions': analysis.negative_mentions,
            })
        
        return {
            'brand_name': brand.name,
            'brand_share_of_voice': float(brand_sov),
            'total_responses': total_responses,
            'total_competitors': analyses.count(),
            'competitors': competitor_list,
            'sampling_run_id': str(sampling_run.id),
            'run_date': sampling_run.created_at.isoformat() if sampling_run.created_at else None
        }


