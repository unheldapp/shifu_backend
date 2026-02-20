"""
Category Brand Registry Loader

Loads and caches category-specific brand registries for accurate brand matching.
Provides utilities for brand recognition, stopword filtering, and normalization.

Usage:
    from app.shared.data.loader import load_category_data, is_known_brand
    
    # Load category data
    data = load_category_data("face-moisturizers-india")
    
    # Check if a name is a known brand
    is_brand, canonical = is_known_brand("cerave", "face-moisturizers-india")
    if is_brand:
        print(f"Found brand: {canonical}")
"""

import json
import logging
import os
from typing import Dict, Set, Tuple, Optional
from pathlib import Path

logger = logging.getLogger(__name__)

# Global cache for loaded category data
_category_cache: Dict[str, dict] = {}

def get_categories_dir() -> Path:
    """Get the path to the categories directory."""
    current_dir = Path(__file__).parent
    return current_dir / "categories"

def slug_to_filename(slug: str) -> str:
    """
    Convert category slug to filename.
    
    Examples:
        "face-moisturizers-india" -> "face_moisturizers_india.json"
        "consumer-health-supplements" -> "consumer_health_supplements.json"
    
    Args:
        slug: Category slug with hyphens
        
    Returns:
        Filename with underscores and .json extension
    """
    return slug.replace("-", "_") + ".json"

def load_category_data(slug: str) -> dict:
    """
    Load category brand registry data from JSON file.
    
    Caches loaded data in memory to avoid repeated file I/O.
    For hierarchical categories, tries exact slug first, then falls back to trying parent relationships.
    
    Args:
        slug: Category slug (e.g., "face-moisturizers-india" or "skincare-india")
        
    Returns:
        Dictionary with category data including brands, stopwords, product_types
        
    Raises:
        FileNotFoundError: If the category file doesn't exist
        json.JSONDecodeError: If the JSON is malformed
    """
    if slug in _category_cache:
        logger.debug(f"Returning cached data for category: {slug}")
        return _category_cache[slug]
    
    categories_dir = get_categories_dir()
    filename = slug_to_filename(slug)
    file_path = categories_dir / filename
    
    if not file_path.exists():
        logger.error(f"Category file not found: {file_path}")
        raise FileNotFoundError(f"Category registry file not found: {filename}")
    
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        
        # Validate required fields
        required_fields = ['category', 'brands', 'stopwords', 'product_types']
        missing_fields = [field for field in required_fields if field not in data]
        if missing_fields:
            logger.warning(f"Category file {filename} missing fields: {missing_fields}")
        
        # Cache the data
        _category_cache[slug] = data
        logger.info(f"Loaded category data for {slug}: {len(data.get('brands', {}))} brands, "
                   f"{len(data.get('stopwords', []))} stopwords")
        
        return data
        
    except json.JSONDecodeError as e:
        logger.error(f"Invalid JSON in category file {filename}: {e}")
        raise
    except Exception as e:
        logger.error(f"Error loading category file {filename}: {e}")
        raise


def load_category_data_for_profile(profile) -> dict:
    """
    Load category brand registry data for a CategoryProfile instance.
    
    For hierarchical categories:
    - Subcategories use their parent category's brand registry
    - Categories and Industries use their own slug
    
    Args:
        profile: CategoryProfile instance with brand_registry_slug property
        
    Returns:
        Dictionary with category data including brands, stopwords, product_types
        Empty dict if no registry file found
    """
    try:
        registry_slug = profile.brand_registry_slug
        return load_category_data(registry_slug)
    except (FileNotFoundError, json.JSONDecodeError) as e:
        logger.warning(f"Could not load category data for profile {profile.name}: {e}")
        return {}

def get_known_brands(slug: str) -> Dict[str, dict]:
    """
    Get the brand registry for a category.
    
    Args:
        slug: Category slug
        
    Returns:
        Dictionary mapping brand names to brand info (aliases, parent_company)
    """
    try:
        data = load_category_data(slug)
        return data.get('brands', {})
    except (FileNotFoundError, json.JSONDecodeError) as e:
        logger.warning(f"Could not load brands for category {slug}: {e}")
        return {}

def get_stopwords(slug: str) -> Set[str]:
    """
    Get stopwords for a category.
    
    Args:
        slug: Category slug
        
    Returns:
        Set of lowercase stopwords to filter out during brand detection
    """
    try:
        data = load_category_data(slug)
        stopwords = data.get('stopwords', [])
        # Convert to lowercase set for fast lookups
        return {word.lower() for word in stopwords if isinstance(word, str)}
    except (FileNotFoundError, json.JSONDecodeError) as e:
        logger.warning(f"Could not load stopwords for category {slug}: {e}")
        return set()

def get_product_types(slug: str) -> list:
    """
    Get product types for a category.
    
    Args:
        slug: Category slug
        
    Returns:
        List of product type strings
    """
    try:
        data = load_category_data(slug)
        return data.get('product_types', [])
    except (FileNotFoundError, json.JSONDecodeError) as e:
        logger.warning(f"Could not load product types for category {slug}: {e}")
        return []

def is_known_brand(name: str, slug: str) -> Tuple[bool, str]:
    """
    Check if a name matches a known brand in the registry.
    
    Performs case-insensitive matching against:
    1. Exact brand names
    2. Brand aliases
    
    Args:
        name: Brand name to check
        slug: Category slug
        
    Returns:
        Tuple of (is_known_brand, canonical_name)
        - is_known_brand: True if the name matches a known brand
        - canonical_name: The canonical brand name from the registry
    """
    if not name or not name.strip():
        return False, ""
    
    name_lower = name.strip().lower()
    brands = get_known_brands(slug)
    
    # First check exact brand name matches
    for brand_name, brand_info in brands.items():
        if brand_name.lower() == name_lower:
            return True, brand_name
    
    # Then check aliases
    for brand_name, brand_info in brands.items():
        aliases = brand_info.get('aliases', [])
        if isinstance(aliases, list):
            for alias in aliases:
                if isinstance(alias, str) and alias.lower() == name_lower:
                    return True, brand_name
    
    return False, ""

def normalize_brand_name(name: str, slug: str) -> str:
    """
    Normalize a brand name to its canonical form from the registry.
    
    If the name matches a known brand or alias, returns the canonical name.
    Otherwise, applies basic normalization (title case).
    
    Args:
        name: Brand name to normalize
        slug: Category slug
        
    Returns:
        Normalized brand name
    """
    if not name or not name.strip():
        return name
    
    is_known, canonical = is_known_brand(name, slug)
    if is_known:
        return canonical
    
    # Basic normalization for unknown brands
    normalized = name.strip()
    
    # Apply title case if all lowercase or all uppercase
    if normalized.islower() or normalized.isupper():
        # Handle hyphenated names properly
        parts = normalized.split('-')
        titled_parts = []
        for part in parts:
            words = part.split()
            titled_words = [word.capitalize() for word in words]
            titled_parts.append(' '.join(titled_words))
        normalized = '-'.join(titled_parts)
    
    return normalized

def get_brand_aliases(brand_name: str, slug: str) -> list:
    """
    Get all aliases for a specific brand.
    
    Args:
        brand_name: Canonical brand name
        slug: Category slug
        
    Returns:
        List of alias strings, empty list if brand not found
    """
    brands = get_known_brands(slug)
    brand_info = brands.get(brand_name, {})
    return brand_info.get('aliases', [])

def get_brand_parent_company(brand_name: str, slug: str) -> Optional[str]:
    """
    Get the parent company for a specific brand.
    
    Args:
        brand_name: Canonical brand name
        slug: Category slug
        
    Returns:
        Parent company name or None if not specified/brand not found
    """
    brands = get_known_brands(slug)
    brand_info = brands.get(brand_name, {})
    return brand_info.get('parent_company')

def is_stopword(word: str, slug: str) -> bool:
    """
    Check if a word should be filtered out as a non-brand stopword.
    
    Args:
        word: Word to check
        slug: Category slug
        
    Returns:
        True if the word should be filtered out
    """
    if not word or not word.strip():
        return True
    
    stopwords = get_stopwords(slug)
    return word.lower().strip() in stopwords

def filter_potential_brands(candidates: list, slug: str) -> list:
    """
    Filter a list of potential brand names, removing stopwords.
    
    Args:
        candidates: List of potential brand name strings
        slug: Category slug
        
    Returns:
        Filtered list with stopwords removed
    """
    filtered = []
    for candidate in candidates:
        if not is_stopword(candidate, slug):
            filtered.append(candidate)
    return filtered

def clear_cache():
    """Clear the category data cache. Useful for testing or runtime updates."""
    global _category_cache
    _category_cache.clear()
    logger.info("Category data cache cleared")

def get_cache_stats() -> Dict[str, int]:
    """
    Get statistics about the current cache state.
    
    Returns:
        Dictionary with cache statistics
    """
    stats = {
        'cached_categories': len(_category_cache),
        'total_cached_brands': sum(
            len(data.get('brands', {})) for data in _category_cache.values()
        )
    }
    return stats

# Preload commonly used categories on module import
def _preload_common_categories():
    """Preload commonly used category files to improve first-access performance."""
    common_categories = [
        'face_moisturizers_india',
    ]
    
    categories_dir = get_categories_dir()
    for filename in common_categories:
        if filename.endswith('.json'):
            slug = filename[:-5].replace('_', '-')
        else:
            slug = filename.replace('_', '-')
            filename = filename + '.json'
        
        file_path = categories_dir / filename
        if file_path.exists():
            try:
                load_category_data(slug)
                logger.debug(f"Preloaded category: {slug}")
            except Exception as e:
                logger.warning(f"Failed to preload category {slug}: {e}")

# Preload on import (but handle errors gracefully)
try:
    _preload_common_categories()
except Exception as e:
    logger.warning(f"Error during category preloading: {e}")