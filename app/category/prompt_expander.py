"""
Layer 2: Persona Expansion

Takes seed queries from Layer 1 and expands them using ONE LLM call.
Generates natural variations that simulate real Indian consumers asking AI chatbots.

Cost-efficient: ~$0.03-0.05 per category with gpt-4o-mini.
"""

import json
import logging
import random
from typing import List, Dict, Any, Optional
from decimal import Decimal

from django.conf import settings
from openai import OpenAI

logger = logging.getLogger(__name__)


class PromptExpander:
    """
    Expands seed queries into natural consumer variations using LLM.
    
    Takes 30 diverse seed queries as examples and generates 200+ variations
    that sound like real messages to ChatGPT.
    """
    
    def __init__(self):
        self._client: Optional[OpenAI] = None

    @property
    def client(self) -> OpenAI:
        if self._client is None:
            self._client = OpenAI(api_key=settings.OPENAI_API_KEY)
        return self._client

    @property
    def _has_api_key(self) -> bool:
        return (
            bool(settings.OPENAI_API_KEY)
            and settings.OPENAI_API_KEY not in ('dummy-key-replace-me', 'your-actual-api-key-here')
        )

    def expand_prompts(
        self, 
        category_profile, 
        seed_queries: List[str], 
        count: int = 200
    ) -> List[Dict[str, Any]]:
        """
        Expand seed queries into natural consumer variations.
        
        Args:
            category_profile: CategoryProfile instance for context
            seed_queries: List of real queries from Layer 1 (query mining)
            count: Number of variations to generate (default: 200)
            
        Returns:
            List of dicts ready for CategoryPrompt creation:
            [{'text': '...', 'source': 'synthetic', 'prompt_role': 'organic', ...}]
        """
        if not self._has_api_key:
            logger.warning("No OpenAI API key available for prompt expansion")
            return []
        
        if not seed_queries:
            logger.warning("No seed queries provided for expansion")
            return []
        
        logger.info(f"Expanding {len(seed_queries)} seed queries into {count} variations")
        
        # Sample diverse seed queries (up to 30 for context)
        sample_count = min(30, len(seed_queries))
        if len(seed_queries) > sample_count:
            sampled_seeds = random.sample(seed_queries, sample_count)
        else:
            sampled_seeds = seed_queries
        
        logger.debug(f"Using {len(sampled_seeds)} seed queries as examples")
        
        # Generate variations via LLM
        try:
            expanded_queries = self._call_llm_for_expansion(
                category_profile, sampled_seeds, count
            )
            
            logger.info(f"Generated {len(expanded_queries)} query variations")
            
            # Convert to CategoryPrompt format
            prompt_dicts = []
            for query in expanded_queries:
                prompt_dict = {
                    'text': query,
                    'stage': self._infer_stage(query),
                    'dimension': self._infer_dimension(query),
                    'intent_type': self._infer_intent_type(query),
                    'persona': '',  # Will be inferred later if needed
                    'prompt_role': 'exploratory',  # Expanded queries are exploratory
                    'source': 'ai_generated',
                    'confidence_score': Decimal('0.65'),  # Moderate confidence for synthetic
                    'metadata': {
                        'generation_source': 'persona_expansion',
                        'model': 'gpt-4o-mini',
                        'expanded_from_seeds': len(sampled_seeds)
                    }
                }
                prompt_dicts.append(prompt_dict)
            
            return prompt_dicts
            
        except Exception as e:
            logger.error(f"Failed to expand prompts: {e}")
            return []

    def _call_llm_for_expansion(
        self, 
        category_profile, 
        seed_queries: List[str], 
        count: int
    ) -> List[str]:
        """
        Call LLM to generate query variations.
        """
        category_name = category_profile.prompt_display_name or category_profile.name
        
        # Build system prompt
        system_prompt = self._build_system_prompt(category_name, count)
        
        # Build user message with seed examples
        seed_examples = '\n'.join(f'- "{query}"' for query in seed_queries)
        user_message = f"""Here are {len(seed_queries)} real search queries as examples:

{seed_examples}

Generate exactly {count} diverse variations following the rules above. Output ONLY a JSON array of strings."""
        
        # Call LLM
        try:
            response = self.client.chat.completions.create(
                model='gpt-4o-mini',
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_message}
                ],
                max_tokens=4000,
                temperature=0.8  # Higher temperature for more variety
            )
            
            content = response.choices[0].message.content or ''
            logger.debug(f"LLM response length: {len(content)} characters")
            
            # Parse JSON response
            queries = self._parse_llm_response(content)
            
            return queries
            
        except Exception as e:
            logger.error(f"LLM call failed: {e}")
            raise

    def _build_system_prompt(self, category_name: str, count: int) -> str:
        """
        Build the system prompt for LLM expansion.
        """
        return f"""You are simulating real Indian consumers asking AI chatbots for product advice. 
Given these real search queries as examples of how people actually ask, generate {count} more queries.

Rules:
- Vary the persona: college student, working professional, new mom, guy clueless about skincare, ingredient nerd, budget hunter, luxury shopper
- Vary constraints: budget (₹100-2000), skin type (oily/dry/combination/sensitive), age, gender, city, season
- Keep it NATURAL — these should sound like real messages to ChatGPT, not formal queries
- Include some Hindi-English mixing ("mere liye best {category_name} konsa hai under 500?")
- Include some incomplete/casual queries ("good {category_name} oily skin india?")
- Include specific scenarios ("going to wedding next week need clear skin fast what {category_name}")
- Some should be long and detailed, some should be 3-4 words
- Don't make every query start with "best" — vary the intent
- Include negative queries ("{category_name} to avoid", "worst brands")
- Include comparison queries ("[brand] vs [brand]")
- Include urgent/desperate queries ("help!! my skin is breaking out need {category_name} asap")
- Include beginner queries ("complete newbie to {category_name} what should I start with")
- Include seasonal queries ("best {category_name} for Delhi summer", "winter {category_name} routine")
- Include price-conscious queries ("cheapest {category_name} that actually works")
- Include premium queries ("luxury {category_name} worth splurging on")

Output as a JSON array of strings. No numbering, no explanations."""

    def _parse_llm_response(self, content: str) -> List[str]:
        """
        Parse LLM response and extract query strings.
        
        Handles markdown code fences, trailing commas, and other LLM quirks.
        """
        # Clean up response
        cleaned = content.strip()
        
        # Remove markdown code fences if present
        if cleaned.startswith('```'):
            lines = cleaned.split('\n')
            # Find first line that's not a fence
            start_idx = 0
            for i, line in enumerate(lines):
                if not line.strip().startswith('```'):
                    start_idx = i
                    break
            
            # Find last line that's not a fence
            end_idx = len(lines) - 1
            for i in range(len(lines) - 1, -1, -1):
                if not lines[i].strip().startswith('```'):
                    end_idx = i
                    break
            
            cleaned = '\n'.join(lines[start_idx:end_idx + 1])
        
        # Find JSON array bounds
        start = cleaned.find('[')
        end = cleaned.rfind(']')
        
        if start == -1 or end == -1:
            logger.error("No JSON array found in LLM response")
            return []
        
        json_str = cleaned[start:end + 1]
        
        # Fix common JSON issues
        json_str = self._fix_json_issues(json_str)
        
        try:
            queries = json.loads(json_str)
            
            if not isinstance(queries, list):
                logger.error("LLM response is not a JSON array")
                return []
            
            # Clean and validate queries
            valid_queries = []
            for query in queries:
                if isinstance(query, str) and len(query.strip()) >= 5:
                    valid_queries.append(query.strip())
            
            logger.debug(f"Parsed {len(valid_queries)} valid queries from LLM response")
            return valid_queries
            
        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse LLM JSON response: {e}")
            logger.debug(f"Problematic JSON: {json_str[:500]}...")
            return []

    def _fix_json_issues(self, json_str: str) -> str:
        """
        Fix common JSON formatting issues from LLM responses.
        """
        import re
        
        # Remove trailing commas before closing brackets/braces
        json_str = re.sub(r',\s*]', ']', json_str)
        json_str = re.sub(r',\s*}', '}', json_str)
        
        # Fix quotes - replace smart quotes with regular quotes
        json_str = json_str.replace('"', '"').replace('"', '"')
        json_str = json_str.replace(''', "'").replace(''', "'")
        
        return json_str

    def _infer_stage(self, query: str) -> str:
        """
        Infer the buyer journey stage from the query text.
        """
        query_lower = query.lower()
        
        # Trust/Risk indicators
        trust_risk_keywords = [
            'safe', 'safety', 'side effect', 'dangerous', 'avoid', 'problem',
            'reaction', 'allergy', 'sensitive', 'harmful', 'toxic', 'bad',
            'worst', 'scam', 'fake', 'trust', 'reliable'
        ]
        
        if any(keyword in query_lower for keyword in trust_risk_keywords):
            return 'trust_risk'
        
        # Comparison indicators
        comparison_keywords = [
            ' vs ', ' or ', 'compare', 'difference', 'better', 'which one',
            'between', 'versus'
        ]
        
        if any(keyword in query_lower for keyword in comparison_keywords):
            return 'comparison'
        
        # Conversion indicators
        conversion_keywords = [
            'buy', 'purchase', 'where to get', 'online', 'amazon', 'nykaa',
            'price', 'cost', 'cheap', 'expensive', 'discount', 'offer',
            'recommend', 'final', 'decide', 'should i'
        ]
        
        if any(keyword in query_lower for keyword in conversion_keywords):
            return 'conversion'
        
        # Consideration indicators
        consideration_keywords = [
            'for oily skin', 'for dry skin', 'for acne', 'for sensitive',
            'under 500', 'under 1000', 'budget', 'beginner', 'routine',
            'how to use', 'ingredients', 'review'
        ]
        
        if any(keyword in query_lower for keyword in consideration_keywords):
            return 'consideration'
        
        # Default to awareness
        return 'awareness'

    def _infer_dimension(self, query: str) -> str:
        """
        Infer the decision dimension from the query text.
        """
        query_lower = query.lower()
        
        # Map keywords to dimensions
        dimension_map = {
            'Product Effectiveness': ['work', 'effective', 'result', 'review', 'rating'],
            'Value for Money': ['price', 'cheap', 'expensive', 'budget', 'value', 'worth', 'cost'],
            'Brand Reputation': ['brand', 'company', 'popular', 'famous', 'trust', 'reliable'],
            'Safety Concerns': ['safe', 'side effect', 'reaction', 'allergy', 'harmful', 'dangerous'],
            'Ingredient Quality': ['ingredient', 'chemical', 'natural', 'organic', 'paraben', 'sulfate'],
            'User Reviews': ['review', 'rating', 'feedback', 'experience', 'opinion'],
            'Availability': ['buy', 'where', 'available', 'store', 'online', 'amazon', 'nykaa'],
            'Expert Recommendations': ['dermatologist', 'expert', 'doctor', 'professional', 'recommend']
        }
        
        for dimension, keywords in dimension_map.items():
            if any(keyword in query_lower for keyword in keywords):
                return dimension
        
        return 'General'

    def _infer_intent_type(self, query: str) -> str:
        """
        Infer the intent type from the query text.
        """
        query_lower = query.lower()
        
        # Compare intent
        if any(word in query_lower for word in [' vs ', ' or ', 'compare', 'difference', 'better']):
            return 'compare'
        
        # Warn intent
        if any(word in query_lower for word in ['avoid', 'bad', 'worst', 'problem', 'side effect']):
            return 'warn'
        
        # Decide intent
        if any(word in query_lower for word in ['should i', 'recommend', 'which', 'buy', 'choose']):
            return 'decide'
        
        # Evaluate intent
        if any(word in query_lower for word in ['best', 'good', 'worth', 'review', 'rating']):
            return 'evaluate'
        
        # Default to explain
        return 'explain'

    def get_expansion_stats(self, prompts: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        Return statistics about the expanded prompts.
        """
        if not prompts:
            return {'total': 0}
        
        # Count by stage
        stage_counts = {}
        intent_counts = {}
        
        for prompt in prompts:
            stage = prompt.get('stage', 'unknown')
            intent = prompt.get('intent_type', 'unknown')
            
            stage_counts[stage] = stage_counts.get(stage, 0) + 1
            intent_counts[intent] = intent_counts.get(intent, 0) + 1
        
        # Calculate query length stats
        lengths = [len(prompt['text'].split()) for prompt in prompts]
        avg_length = sum(lengths) / len(lengths) if lengths else 0
        
        return {
            'total': len(prompts),
            'by_stage': stage_counts,
            'by_intent': intent_counts,
            'avg_query_length': round(avg_length, 1),
            'min_length': min(lengths) if lengths else 0,
            'max_length': max(lengths) if lengths else 0,
            'model_used': 'gpt-4o-mini'
        }