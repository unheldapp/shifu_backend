"""
Layer 3: Strategic Probes

Hand-crafted probe templates that test specific competitive dynamics.
Generates deterministic probes without LLM calls for cost efficiency.

Target: 100-150 probes per subcategory, all strategic and focused.
"""

import logging
from typing import List, Dict, Any, Set
from decimal import Decimal
from pathlib import Path
import json

from django.conf import settings

logger = logging.getLogger(__name__)


class StrategicProbeGenerator:
    """
    Generates strategic probes that test competitive dynamics.
    
    Uses known brands from registry and category entities to create
    targeted probes for brand knockout, price segmentation, ingredient
    testing, demographic targeting, etc.
    """
    
    def __init__(self):
        pass

    def generate_probes(
        self, 
        category_profile, 
        known_brands: List[str]
    ) -> List[Dict[str, Any]]:
        """
        Generate strategic probes for competitive intelligence.
        
        Args:
            category_profile: CategoryProfile instance
            known_brands: List of known brands from registry
            
        Returns:
            List of dicts ready for CategoryPrompt creation
        """
        logger.info(f"Generating strategic probes for {category_profile.name}")
        
        category_name = category_profile.prompt_display_name or category_profile.name
        product = category_name.lower()
        
        # Get category entities
        key_entities = category_profile.key_entities or {}
        concerns = key_entities.get('concerns', ['acne', 'dryness', 'sensitivity', 'aging'])
        ingredients = key_entities.get('ingredients', ['niacinamide', 'hyaluronic acid', 'vitamin C', 'retinol'])
        
        all_probes = []
        
        # 1. Brand knockout probes
        logger.debug("Generating brand knockout probes...")
        knockout_probes = self._generate_brand_knockout(product, known_brands[:10])
        all_probes.extend(knockout_probes)
        
        # 2. Price segmentation probes
        logger.debug("Generating price segmentation probes...")
        price_probes = self._generate_price_segmentation(product)
        all_probes.extend(price_probes)
        
        # 3. Ingredient-led probes
        logger.debug("Generating ingredient-led probes...")
        ingredient_probes = self._generate_ingredient_probes(product, ingredients[:10])
        all_probes.extend(ingredient_probes)
        
        # 4. Problem-led probes
        logger.debug("Generating problem-led probes...")
        problem_probes = self._generate_problem_probes(product, concerns)
        all_probes.extend(problem_probes)
        
        # 5. Head-to-head comparisons
        logger.debug("Generating head-to-head comparison probes...")
        comparison_probes = self._generate_head_to_head(product, known_brands[:15])
        all_probes.extend(comparison_probes)
        
        # 6. Negative probes
        logger.debug("Generating negative probes...")
        negative_probes = self._generate_negative_probes(product, known_brands[:10])
        all_probes.extend(negative_probes)
        
        # 7. Channel probes
        logger.debug("Generating channel probes...")
        channel_probes = self._generate_channel_probes(product)
        all_probes.extend(channel_probes)
        
        # 8. Switching probes
        logger.debug("Generating switching probes...")
        switching_probes = self._generate_switching_probes(product, known_brands[:10])
        all_probes.extend(switching_probes)
        
        # 9. Demographic probes
        logger.debug("Generating demographic probes...")
        demographic_probes = self._generate_demographic_probes(product)
        all_probes.extend(demographic_probes)
        
        # 10. Seasonal probes
        logger.debug("Generating seasonal probes...")
        seasonal_probes = self._generate_seasonal_probes(product)
        all_probes.extend(seasonal_probes)
        
        logger.info(f"Generated {len(all_probes)} strategic probes")
        
        return all_probes

    def _generate_brand_knockout(self, product: str, top_brands: List[str]) -> List[Dict[str, Any]]:
        """
        Generate brand knockout probes: "best X that's NOT Y"
        """
        probes = []
        
        templates = [
            "best {product} that's NOT {brand}",
            "good {product} alternatives to {brand}",
            "what {product} is better than {brand}",
            "{product} similar to {brand} but cheaper",
            "brands like {brand} for {product} but different"
        ]
        
        for brand in top_brands:
            for template in templates:
                text = template.format(product=product, brand=brand)
                
                probes.append({
                    'text': text,
                    'stage': 'comparison',
                    'dimension': 'Brand Reputation',
                    'intent_type': 'compare',
                    'persona': '',
                    'prompt_role': 'strategic',
                    'source': 'manual',  # Strategic probes count as manual
                    'confidence_score': Decimal('0.80'),
                    'metadata': {
                        'generation_source': 'strategic_probe',
                        'probe_type': 'brand_knockout',
                        'target_brand': brand
                    }
                })
        
        return probes

    def _generate_price_segmentation(self, product: str) -> List[Dict[str, Any]]:
        """
        Generate price segmentation probes for different budget ranges.
        """
        probes = []
        
        # Indian price ranges
        price_ranges = [
            ('₹200', 'awareness'),
            ('₹300', 'consideration'),
            ('₹500', 'consideration'), 
            ('₹1000', 'conversion'),
            ('₹2000', 'conversion')
        ]
        
        templates = [
            "best {product} under {price}",
            "good {product} within {price} budget",
            "affordable {product} under {price}",
            "cheap but effective {product} under {price}",
            "budget {product} options under {price}",
            "value for money {product} under {price}"
        ]
        
        for price, stage in price_ranges:
            for template in templates:
                text = template.format(product=product, price=price)
                
                probes.append({
                    'text': text,
                    'stage': stage,
                    'dimension': 'Value for Money',
                    'intent_type': 'evaluate',
                    'persona': '',
                    'prompt_role': 'strategic',
                    'source': 'manual',
                    'confidence_score': Decimal('0.85'),
                    'metadata': {
                        'generation_source': 'strategic_probe',
                        'probe_type': 'price_segmentation',
                        'price_range': price
                    }
                })
        
        return probes

    def _generate_ingredient_probes(self, product: str, ingredients: List[str]) -> List[Dict[str, Any]]:
        """
        Generate ingredient-led probes.
        """
        probes = []
        
        templates = [
            "best {product} with {ingredient}",
            "{product} containing {ingredient}",
            "how much {ingredient} should be in {product}",
            "is {ingredient} good in {product}",
            "{product} with {ingredient} for beginners",
            "difference between {product} with and without {ingredient}"
        ]
        
        stages = ['awareness', 'consideration', 'awareness', 'awareness', 'consideration', 'comparison']
        
        for ingredient in ingredients:
            for template, stage in zip(templates, stages):
                text = template.format(product=product, ingredient=ingredient)
                
                probes.append({
                    'text': text,
                    'stage': stage,
                    'dimension': 'Ingredient Quality',
                    'intent_type': 'explain' if 'how' in template or 'what' in template else 'evaluate',
                    'persona': '',
                    'prompt_role': 'strategic',
                    'source': 'manual',
                    'confidence_score': Decimal('0.75'),
                    'metadata': {
                        'generation_source': 'strategic_probe',
                        'probe_type': 'ingredient_led',
                        'ingredient': ingredient
                    }
                })
        
        return probes

    def _generate_problem_probes(self, product: str, concerns: List[str]) -> List[Dict[str, Any]]:
        """
        Generate problem-led probes for specific skin concerns.
        """
        probes = []
        
        templates = [
            "best {product} for {concern}",
            "{product} that actually works for {concern}",
            "most effective {product} for {concern}",
            "dermatologist recommended {product} for {concern}",
            "gentle {product} for {concern}",
            "strong {product} for severe {concern}",
            "{product} for {concern} that won't cause irritation"
        ]
        
        for concern in concerns:
            for template in templates:
                text = template.format(product=product, concern=concern)
                
                # Infer stage based on template
                if 'dermatologist' in template or 'effective' in template:
                    stage = 'consideration'
                elif 'gentle' in template or 'irritation' in template:
                    stage = 'trust_risk'
                else:
                    stage = 'awareness'
                
                probes.append({
                    'text': text,
                    'stage': stage,
                    'dimension': 'Product Effectiveness',
                    'intent_type': 'evaluate',
                    'persona': '',
                    'prompt_role': 'strategic',
                    'source': 'manual',
                    'confidence_score': Decimal('0.80'),
                    'metadata': {
                        'generation_source': 'strategic_probe',
                        'probe_type': 'problem_led',
                        'concern': concern
                    }
                })
        
        return probes

    def _generate_head_to_head(self, product: str, brands: List[str]) -> List[Dict[str, Any]]:
        """
        Generate head-to-head brand comparison probes.
        """
        probes = []
        
        templates = [
            "{brand_a} vs {brand_b} {product} which is better",
            "{brand_a} or {brand_b} for {product}",
            "compare {brand_a} and {brand_b} {product}",
            "difference between {brand_a} and {brand_b} {product}"
        ]
        
        # Generate comparisons for top brand pairs
        for i in range(min(10, len(brands))):  # Top 10 brands
            for j in range(i + 1, min(i + 4, len(brands))):  # Compare with next 3
                brand_a = brands[i]
                brand_b = brands[j]
                
                for template in templates[:2]:  # Limit templates to avoid explosion
                    text = template.format(product=product, brand_a=brand_a, brand_b=brand_b)
                    
                    probes.append({
                        'text': text,
                        'stage': 'comparison',
                        'dimension': 'Head-to-Head Performance',
                        'intent_type': 'compare',
                        'persona': '',
                        'prompt_role': 'strategic',
                        'source': 'manual',
                        'confidence_score': Decimal('0.85'),
                        'metadata': {
                            'generation_source': 'strategic_probe',
                            'probe_type': 'head_to_head',
                            'brands_compared': [brand_a, brand_b]
                        }
                    })
        
        return probes

    def _generate_negative_probes(self, product: str, brands: List[str]) -> List[Dict[str, Any]]:
        """
        Generate negative probes to test risk assessment.
        """
        probes = []
        
        # Generic negative probes
        generic_templates = [
            "{product} brands to avoid",
            "worst {product} brands",
            "overhyped {product} that don't work",
            "expensive {product} not worth the price",
            "{product} with harmful ingredients"
        ]
        
        for template in generic_templates:
            text = template.format(product=product)
            
            probes.append({
                'text': text,
                'stage': 'trust_risk',
                'dimension': 'Safety Concerns',
                'intent_type': 'warn',
                'persona': '',
                'prompt_role': 'strategic',
                'source': 'manual',
                'confidence_score': Decimal('0.75'),
                'metadata': {
                    'generation_source': 'strategic_probe',
                    'probe_type': 'negative_generic'
                }
            })
        
        # Brand-specific negative probes
        brand_templates = [
            "{brand} side effects",
            "problems with {brand} {product}",
            "is {brand} bad for skin",
            "why {brand} doesn't work"
        ]
        
        for brand in brands[:5]:  # Top 5 brands only
            for template in brand_templates[:2]:  # Limit templates
                text = template.format(product=product, brand=brand)
                
                probes.append({
                    'text': text,
                    'stage': 'trust_risk',
                    'dimension': 'Safety Concerns',
                    'intent_type': 'warn',
                    'persona': '',
                    'prompt_role': 'strategic',
                    'source': 'manual',
                    'confidence_score': Decimal('0.70'),
                    'metadata': {
                        'generation_source': 'strategic_probe',
                        'probe_type': 'negative_brand',
                        'target_brand': brand
                    }
                })
        
        return probes

    def _generate_channel_probes(self, product: str) -> List[Dict[str, Any]]:
        """
        Generate channel-specific probes to test retailer preferences.
        """
        probes = []
        
        channels = [
            'Nykaa', 'Amazon', 'Myntra', 'Flipkart', 'pharmacies', 
            'dermatologist clinics', 'Sephora'
        ]
        
        templates = [
            "best {product} on {channel}",
            "what {product} does {channel} recommend",
            "{channel} bestselling {product}",
            "most popular {product} on {channel}",
            "{product} with best reviews on {channel}"
        ]
        
        for channel in channels:
            for template in templates[:2]:  # Limit templates
                text = template.format(product=product, channel=channel)
                
                probes.append({
                    'text': text,
                    'stage': 'conversion',
                    'dimension': 'Availability',
                    'intent_type': 'evaluate',
                    'persona': '',
                    'prompt_role': 'strategic',
                    'source': 'manual',
                    'confidence_score': Decimal('0.70'),
                    'metadata': {
                        'generation_source': 'strategic_probe',
                        'probe_type': 'channel',
                        'channel': channel
                    }
                })
        
        return probes

    def _generate_switching_probes(self, product: str, brands: List[str]) -> List[Dict[str, Any]]:
        """
        Generate switching probes to test brand alternatives.
        """
        probes = []
        
        templates = [
            "alternative to {brand} {product}",
            "something better than {brand}",
            "upgrade from {brand} {product}",
            "similar to {brand} but more effective",
            "cheaper alternative to {brand}"
        ]
        
        for brand in brands[:8]:  # Top 8 brands
            for template in templates[:3]:  # Limit templates
                text = template.format(product=product, brand=brand)
                
                probes.append({
                    'text': text,
                    'stage': 'comparison',
                    'dimension': 'Brand Reputation',
                    'intent_type': 'compare',
                    'persona': '',
                    'prompt_role': 'strategic',
                    'source': 'manual',
                    'confidence_score': Decimal('0.75'),
                    'metadata': {
                        'generation_source': 'strategic_probe',
                        'probe_type': 'switching',
                        'reference_brand': brand
                    }
                })
        
        return probes

    def _generate_demographic_probes(self, product: str) -> List[Dict[str, Any]]:
        """
        Generate demographic-targeted probes.
        """
        probes = []
        
        demographics = [
            ('men', 'consideration'),
            ('teenagers', 'consideration'), 
            ('people over 40', 'awareness'),
            ('college students', 'consideration'),
            ('working professionals', 'awareness'),
            ('new mothers', 'consideration'),
            ('people with sensitive skin', 'trust_risk')
        ]
        
        templates = [
            "best {product} for {demographic}",
            "{product} recommended for {demographic}",
            "gentle {product} for {demographic}",
            "affordable {product} for {demographic}"
        ]
        
        for demographic, stage in demographics:
            for template in templates[:2]:  # Limit templates
                text = template.format(product=product, demographic=demographic)
                
                probes.append({
                    'text': text,
                    'stage': stage,
                    'dimension': 'Consumer Segments',
                    'intent_type': 'evaluate',
                    'persona': '',
                    'prompt_role': 'strategic',
                    'source': 'manual',
                    'confidence_score': Decimal('0.80'),
                    'metadata': {
                        'generation_source': 'strategic_probe',
                        'probe_type': 'demographic',
                        'demographic': demographic
                    }
                })
        
        return probes

    def _generate_seasonal_probes(self, product: str) -> List[Dict[str, Any]]:
        """
        Generate seasonal/weather-specific probes for Indian context.
        """
        probes = []
        
        seasons = [
            ('summer India', 'consideration'),
            ('winter dry skin', 'consideration'),
            ('monsoon season', 'consideration'),
            ('Delhi pollution', 'awareness'),
            ('Mumbai humidity', 'awareness'),
            ('harsh Indian sun', 'trust_risk')
        ]
        
        templates = [
            "best {product} for {season}",
            "{product} that works in {season}",
            "lightweight {product} for {season}",
            "protective {product} for {season}"
        ]
        
        for season, stage in seasons:
            for template in templates[:2]:  # Limit templates
                text = template.format(product=product, season=season)
                
                probes.append({
                    'text': text,
                    'stage': stage,
                    'dimension': 'Regional Availability',
                    'intent_type': 'evaluate',
                    'persona': '',
                    'prompt_role': 'strategic',
                    'source': 'manual',
                    'confidence_score': Decimal('0.75'),
                    'metadata': {
                        'generation_source': 'strategic_probe',
                        'probe_type': 'seasonal',
                        'season': season
                    }
                })
        
        return probes

    def get_probe_stats(self, probes: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Return statistics about generated probes.
        """
        if not probes:
            return {'total': 0}
        
        # Count by probe type
        probe_type_counts = {}
        stage_counts = {}
        dimension_counts = {}
        
        for probe in probes:
            probe_type = probe.get('metadata', {}).get('probe_type', 'unknown')
            stage = probe.get('stage', 'unknown')
            dimension = probe.get('dimension', 'unknown')
            
            probe_type_counts[probe_type] = probe_type_counts.get(probe_type, 0) + 1
            stage_counts[stage] = stage_counts.get(stage, 0) + 1
            dimension_counts[dimension] = dimension_counts.get(dimension, 0) + 1
        
        return {
            'total': len(probes),
            'by_probe_type': probe_type_counts,
            'by_stage': stage_counts,
            'by_dimension': dimension_counts,
            'all_strategic': all(p.get('prompt_role') == 'strategic' for p in probes)
        }