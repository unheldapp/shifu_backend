#!/usr/bin/env python
"""
Test the prompt tiering system to verify scan filtering works correctly.
"""
import os
import sys
import django

# Setup Django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
sys.path.append('/Users/zero_iteration/Desktop/workspace/marketing')
django.setup()

from app.category.models import CategoryProfile, CategoryPrompt
from app.category.scan_service import CategoryScanService


def test_tiering_system():
    """Test that scan service correctly filters prompts by tier."""
    # Get face-wash-india category
    try:
        category = CategoryProfile.objects.get(slug='face-wash-india')
        print(f"Testing category: {category.name}")
    except CategoryProfile.DoesNotExist:
        print("face-wash-india category not found!")
        return
    
    # Show current tier distribution
    total_prompts = CategoryPrompt.objects.filter(category=category, is_active=True).count()
    tier1_count = CategoryPrompt.objects.filter(category=category, is_active=True, tier=1).count()
    tier2_count = CategoryPrompt.objects.filter(category=category, is_active=True, tier__lte=2).count()
    tier3_count = CategoryPrompt.objects.filter(category=category, is_active=True, tier__lte=3).count()
    
    print(f"\n=== Tier Distribution ===")
    print(f"Total active prompts: {total_prompts}")
    print(f"Tier 1 only: {tier1_count}")
    print(f"Tier 1-2: {tier2_count}")
    print(f"Tier 1-3: {tier3_count}")
    
    # Test scan service filtering
    scan_service = CategoryScanService()
    
    print(f"\n=== Testing Scan Service Filtering ===")
    
    # Test different scan types
    scan_types = [
        ('full', 1),
        ('deep', 2), 
        ('exhaustive', 3)
    ]
    
    for scan_type, expected_max_tier in scan_types:
        print(f"\nTesting scan_type='{scan_type}' (should use max_tier={expected_max_tier})")
        
        try:
            # Create a test scan record (don't execute, just create to test filtering)
            scan = scan_service.create_scan(
                category=category,
                scan_type=scan_type,
                model='gpt-4o-mini'
            )
            
            actual_prompts = scan.executions.count()
            expected_prompts = CategoryPrompt.objects.filter(
                category=category,
                is_active=True,
                tier__lte=expected_max_tier,
                prompt_role__in=['canonical', 'exploratory']
            ).count()
            
            print(f"  Expected prompts: {expected_prompts}")
            print(f"  Actual prompts: {actual_prompts}")
            print(f"  Match: {'✓' if actual_prompts == expected_prompts else '✗'}")
            
            # Check metadata
            scan_metadata = scan.metadata or {}
            actual_max_tier = scan_metadata.get('max_tier')
            print(f"  Metadata max_tier: {actual_max_tier}")
            print(f"  Metadata match: {'✓' if actual_max_tier == expected_max_tier else '✗'}")
            
            # Clean up test scan
            scan.delete()
            
        except Exception as e:
            print(f"  Error: {e}")
    
    # Test explicit max_tier parameter
    print(f"\n=== Testing Explicit max_tier Parameter ===")
    
    for max_tier in [1, 2, 3]:
        try:
            scan = scan_service.create_scan(
                category=category,
                scan_type='full',  # Default scan type
                model='gpt-4o-mini',
                max_tier=max_tier  # Override with explicit tier
            )
            
            actual_prompts = scan.executions.count()
            expected_prompts = CategoryPrompt.objects.filter(
                category=category,
                is_active=True,
                tier__lte=max_tier,
                prompt_role__in=['canonical', 'exploratory']
            ).count()
            
            print(f"max_tier={max_tier}: {actual_prompts} prompts (expected {expected_prompts}) {'✓' if actual_prompts == expected_prompts else '✗'}")
            
            # Clean up
            scan.delete()
            
        except Exception as e:
            print(f"max_tier={max_tier}: Error - {e}")
    
    # Test API endpoint
    print(f"\n=== Testing API Endpoint ===")
    try:
        from app.category.views import CategoryProfileViewSet
        from rest_framework.test import APIRequestFactory
        from django.contrib.auth import get_user_model
        
        User = get_user_model()
        user = User.objects.first()  # Get any user
        
        if user:
            factory = APIRequestFactory()
            request = factory.get(f'/api/category/profiles/{category.slug}/prompt-tiers/')
            request.user = user
            
            viewset = CategoryProfileViewSet()
            viewset.request = request
            
            response = viewset.prompt_tiers(request, slug=category.slug)
            data = response.data
            
            print(f"API Response:")
            print(f"  Total prompts: {data.get('total_prompts')}")
            print(f"  Tier 1 count: {data.get('tier_1', {}).get('count')}")
            print(f"  Tier 2 count: {data.get('tier_2', {}).get('count')}")  
            print(f"  Tier 3 count: {data.get('tier_3', {}).get('count')}")
            print(f"  Scan types available: {list(data.get('scan_types', {}).keys())}")
            
        else:
            print("  No users found to test API endpoint")
            
    except Exception as e:
        print(f"  API test error: {e}")
    
    print(f"\n=== Sample Prompts by Tier ===")
    for tier in [1, 2, 3]:
        tier_name = {1: 'Core', 2: 'Deep', 3: 'Exhaustive'}[tier]
        sample_prompts = CategoryPrompt.objects.filter(
            category=category, 
            tier=tier, 
            is_active=True
        ).order_by('?')[:3]  # Random sample
        print(f"\nTier {tier} ({tier_name}):")
        for prompt in sample_prompts:
            print(f"  • {prompt.text}")


if __name__ == '__main__':
    test_tiering_system()