#!/usr/bin/env python
"""
Re-tier existing face-wash-india prompts using the new tiering logic.
"""
import os
import sys
import django
from decimal import Decimal

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
sys.path.append('/Users/zero_iteration/Desktop/workspace/marketing')
django.setup()

from app.category.models import CategoryProfile, CategoryPrompt
from app.category.prompt_service import CategoryPromptService


def retier_existing_prompts():
    """Re-tier existing prompts using the new tiering logic."""
    # Get face-wash-india category
    try:
        category = CategoryProfile.objects.get(slug='face-wash-india')
        print(f"Found category: {category.name}")
    except CategoryProfile.DoesNotExist:
        print("face-wash-india category not found!")
        return
    
    # Get all existing prompts
    prompts = CategoryPrompt.objects.filter(category=category)
    total_prompts = prompts.count()
    print(f"Found {total_prompts} existing prompts to re-tier")
    
    if total_prompts == 0:
        print("No prompts to re-tier")
        return
    
    # Initialize prompt service for tiering logic
    prompt_service = CategoryPromptService()
    
    # Track tier distribution
    tier_counts = {1: 0, 2: 0, 3: 0}
    updated_count = 0
    
    # Process prompts in batches
    batch_size = 50
    for i in range(0, total_prompts, batch_size):
        batch = prompts[i:i + batch_size]
        print(f"Processing batch {i//batch_size + 1}/{(total_prompts + batch_size - 1)//batch_size}")
        
        for prompt in batch:
            # Convert to dict format for tiering logic
            prompt_dict = {
                'text': prompt.text,
                'stage': prompt.stage,
                'dimension': prompt.dimension,
                'intent_type': prompt.intent_type,
                'persona': prompt.persona,
                'prompt_role': prompt.prompt_role,
                'source': prompt.source,
                'metadata': prompt.metadata or {}
            }
            
            # Apply tiering logic
            new_tier = prompt_service._assign_tier(prompt_dict)
            
            # Update if changed
            if prompt.tier != new_tier:
                prompt.tier = new_tier
                updated_count += 1
            
            tier_counts[new_tier] += 1
        
        # Bulk update this batch
        CategoryPrompt.objects.bulk_update(batch, ['tier'], batch_size=batch_size)
    
    print(f"\nRe-tiering complete!")
    print(f"Total prompts processed: {total_prompts}")
    print(f"Prompts updated: {updated_count}")
    print(f"\nTier Distribution:")
    print(f"  Tier 1 (Core): {tier_counts[1]} prompts ({tier_counts[1]/total_prompts*100:.1f}%)")
    print(f"  Tier 2 (Deep): {tier_counts[2]} prompts ({tier_counts[2]/total_prompts*100:.1f}%)")
    print(f"  Tier 3 (Exhaustive): {tier_counts[3]} prompts ({tier_counts[3]/total_prompts*100:.1f}%)")
    
    # Show some sample prompts from each tier
    print(f"\n=== Sample Prompts by Tier ===")
    for tier in [1, 2, 3]:
        tier_name = {1: 'Core', 2: 'Deep', 3: 'Exhaustive'}[tier]
        sample_prompts = CategoryPrompt.objects.filter(category=category, tier=tier)[:5]
        print(f"\nTier {tier} ({tier_name}) samples:")
        for i, prompt in enumerate(sample_prompts, 1):
            print(f"  {i}. {prompt.text}")
    
    return {
        'total_prompts': total_prompts,
        'tier_distribution': tier_counts,
        'updated_count': updated_count
    }


if __name__ == '__main__':
    retier_existing_prompts()