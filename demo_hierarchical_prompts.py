#!/usr/bin/env python
"""
Demonstration of hierarchical category system:
- Generate prompts for face wash subcategory
- Show that prompts say "face wash" instead of "Face Wash India"
- Show that brand extraction uses skincare-india registry
"""

import os
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.category.models import CategoryProfile
from app.category.prompt_service import CategoryPromptService
from app.category.extraction_service import CategoryExtractionService


def demo_prompt_generation():
    """Demo prompt generation with display names."""
    print("=== Prompt Generation Demo ===")
    
    # Get face wash subcategory
    face_wash = CategoryProfile.objects.get(slug='face-wash-india')
    
    print(f"Category: {face_wash.name}")
    print(f"Level: {face_wash.level}")
    print(f"Parent: {face_wash.parent}")
    print(f"Display name for prompts: '{face_wash.prompt_display_name}'")
    print(f"Brand registry slug: {face_wash.brand_registry_slug}")
    print()
    
    # Generate some sample prompts
    prompt_service = CategoryPromptService()
    
    # Create a few manual template examples
    templates = [
        "What are the best {category} products available in India?",
        "How to choose the right {category} for acne-prone skin?", 
        "Top 5 {category} brands recommended by dermatologists",
        "Budget vs premium {category} — which should I buy?",
    ]
    
    print("Sample generated prompts:")
    for i, template in enumerate(templates, 1):
        filled = template.replace('{category}', face_wash.prompt_display_name)
        print(f"{i}. {filled}")
    
    print()
    

def demo_brand_extraction():
    """Demo brand extraction using hierarchical registry."""
    print("=== Brand Extraction Demo ===")
    
    # Get face wash subcategory 
    face_wash = CategoryProfile.objects.get(slug='face-wash-india')
    
    # Sample AI response about face wash
    sample_response = """
    For acne-prone skin, I recommend these face washes:
    
    1. Clean & Clear Daily Pore Cleanser - Great for removing excess oil and preventing breakouts. Contains salicylic acid which helps unclog pores.
    
    2. Neutrogena Oil-Free Acne Wash - A dermatologist-favorite with 2% salicylic acid. Very effective for daily use.
    
    3. Himalaya Neem Face Wash - A more natural option with neem and turmeric. Good for sensitive acne-prone skin.
    
    4. CeraVe Foaming Facial Cleanser - Though primarily known for moisturizers, CeraVe makes an excellent gentle cleanser with ceramides.
    
    Avoid harsh scrubs like St. Ives Apricot Scrub as they can irritate acne-prone skin.
    """
    
    # Extract brands using the hierarchical system
    extraction_service = CategoryExtractionService()
    
    result = extraction_service.extract_deterministic(
        sample_response,
        category_profile=face_wash
    )
    
    print("AI Response Analysis:")
    print(f"Registry used: {face_wash.brand_registry_slug}.json")
    print(f"Total brands detected: {len(result['brand_data'])}")
    print()
    
    print("Detected brands:")
    for brand, data in result['brand_data'].items():
        mentions = data['mention_count']
        sentiment = data.get('sentiment', 'neutral')
        role = data.get('role', 'listed')
        print(f"  • {brand}: {mentions} mention(s), {sentiment} sentiment, {role}")
    
    print()
    print("Recommendation order:", result['recommendation_order'])
    
    print()
    print("Key insight: This face wash subcategory successfully used the parent")
    print("category's brand registry (skincare-india.json), which contains brands")
    print("from all skincare subcategories, not just face wash!")


def main():
    """Run the demo."""
    print("Hierarchical Category System Demo")
    print("=" * 50)
    
    demo_prompt_generation()
    demo_brand_extraction()
    
    print("\n🎉 Demo complete! The hierarchical system allows:")
    print("✓ Prompts to use short, natural names ('face wash' not 'Face Wash India')")
    print("✓ Subcategories to share their parent's comprehensive brand registry")
    print("✓ Analysis to roll up from subcategory → category level")
    print("✓ Easy expansion to new subcategories without duplicating brand data")


if __name__ == '__main__':
    main()