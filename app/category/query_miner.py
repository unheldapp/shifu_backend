"""
Layer 1: Real Query Mining

Scrapes real consumer queries from free sources:
1. Google Autocomplete API (free, no key needed)
2. Reddit search (public search, no auth)
3. "People Also Ask" style queries using brand registry

Handles rate limiting, caching, and deduplication.
"""

import json
import re
import time
import logging
import requests
from typing import List, Dict, Set, Optional
from pathlib import Path
from urllib.parse import quote_plus
from django.conf import settings

logger = logging.getLogger(__name__)


class QueryMiner:
    """
    Mines real consumer queries from free sources.
    
    Results are cached to avoid re-scraping and deduplicated 
    for quality output.
    """
    
    def __init__(self, cache_dir: Optional[str] = None):
        if cache_dir:
            self.cache_dir = Path(cache_dir)
        else:
            # Default to app/shared/data/mined_queries/
            self.cache_dir = Path(settings.BASE_DIR) / 'app' / 'shared' / 'data' / 'mined_queries'
        
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        
        # Rate limiting - 1 second between requests
        self.request_delay = 1.0
        self.last_request_time = 0
        
        # Session for connection pooling
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
        })

    def mine_queries(self, category_profile, force_refresh: bool = False) -> List[str]:
        """
        Mine real queries for a category using all available sources.
        
        Args:
            category_profile: CategoryProfile instance
            force_refresh: If True, ignore cache and re-scrape
            
        Returns:
            List of deduplicated query strings
        """
        display_name = category_profile.prompt_display_name or category_profile.name
        slug = category_profile.slug
        
        # Check cache first
        cache_file = self.cache_dir / f'{slug}.json'
        if not force_refresh and cache_file.exists():
            try:
                with open(cache_file, 'r', encoding='utf-8') as f:
                    cached_data = json.load(f)
                logger.info(f"Loaded {len(cached_data.get('queries', []))} cached queries for {slug}")
                return cached_data.get('queries', [])
            except (json.JSONDecodeError, KeyError) as e:
                logger.warning(f"Failed to load cache for {slug}: {e}")
        
        logger.info(f"Mining queries for '{display_name}' (slug: {slug})")
        
        all_queries = []
        
        # Layer 1.1: Google Autocomplete
        logger.info("Mining from Google Autocomplete...")
        google_queries = self._mine_google_autocomplete(display_name)
        all_queries.extend(google_queries)
        logger.info(f"Found {len(google_queries)} Google autocomplete queries")
        
        # Layer 1.2: Reddit search
        logger.info("Mining from Reddit...")
        reddit_queries = self._mine_reddit(display_name)
        all_queries.extend(reddit_queries)
        logger.info(f"Found {len(reddit_queries)} Reddit queries")
        
        # Layer 1.3: People Also Ask patterns
        logger.info("Generating 'People Also Ask' patterns...")
        paa_queries = self._generate_people_also_ask(category_profile)
        all_queries.extend(paa_queries)
        logger.info(f"Generated {len(paa_queries)} 'People Also Ask' queries")
        
        # Deduplicate
        logger.info("Deduplicating queries...")
        deduplicated = self._deduplicate_queries(all_queries)
        logger.info(f"Deduplicated: {len(all_queries)} -> {len(deduplicated)} queries")
        
        # Save to cache
        cache_data = {
            'category': slug,
            'display_name': display_name,
            'mined_at': time.time(),
            'sources': {
                'google_autocomplete': len(google_queries),
                'reddit': len(reddit_queries),
                'people_also_ask': len(paa_queries)
            },
            'total_before_dedup': len(all_queries),
            'queries': deduplicated
        }
        
        try:
            with open(cache_file, 'w', encoding='utf-8') as f:
                json.dump(cache_data, f, indent=2, ensure_ascii=False)
            logger.info(f"Cached {len(deduplicated)} queries to {cache_file}")
        except Exception as e:
            logger.error(f"Failed to save cache for {slug}: {e}")
        
        return deduplicated

    def _mine_google_autocomplete(self, display_name: str) -> List[str]:
        """
        Mine queries from Google Autocomplete API.
        
        Fires 15-20 seed queries and collects 8-10 suggestions per seed.
        Target: 150-200 real queries.
        """
        
        # Seed query templates
        seed_templates = [
            "best {product}",
            "best {product} for oily skin",
            "best {product} India",
            "best {product} under 500",
            "{product} for acne",
            "{product} for dry skin",
            "{product} for sensitive skin",
            "{product} recommendation",
            "which {product} should I buy",
            "{product} vs",
            "affordable {product}",
            "dermatologist recommended {product}",
            "natural {product}",
            "{product} without chemicals",
            "men's {product}",
            "cheap {product}",
            "good {product} for beginners",
            "{product} for combination skin",
            "{product} brands in India",
            "top {product} 2026"
        ]
        
        all_queries = []
        product = display_name.lower()
        
        for template in seed_templates:
            seed_query = template.format(product=product)
            
            try:
                suggestions = self._get_google_suggestions(seed_query)
                all_queries.extend(suggestions)
                logger.debug(f"Seed '{seed_query}' -> {len(suggestions)} suggestions")
                
                # Rate limiting
                self._rate_limit()
                
            except Exception as e:
                logger.warning(f"Failed to get suggestions for '{seed_query}': {e}")
                continue
        
        return all_queries

    def _get_google_suggestions(self, query: str) -> List[str]:
        """
        Get autocomplete suggestions from Google.
        
        Uses the public Google Suggest API.
        """
        url = "http://suggestqueries.google.com/complete/search"
        params = {
            'client': 'firefox',
            'q': query
        }
        
        try:
            response = self.session.get(url, params=params, timeout=10)
            response.raise_for_status()
            
            # Response is JSON array: [query, [suggestions]]
            data = response.json()
            if len(data) >= 2 and isinstance(data[1], list):
                return data[1]
            else:
                logger.warning(f"Unexpected Google Suggest response format for '{query}'")
                return []
                
        except requests.RequestException as e:
            logger.warning(f"Google Suggest request failed for '{query}': {e}")
            return []
        except json.JSONDecodeError as e:
            logger.warning(f"Failed to parse Google Suggest response for '{query}': {e}")
            return []

    def _mine_reddit(self, display_name: str) -> List[str]:
        """
        Mine queries from Reddit search.
        
        Searches relevant skincare subreddits for post titles.
        Target: 50-75 real queries.
        """
        
        subreddits = [
            'IndianSkincareAddicts',
            'skincareaddictsindia',
            'SkincareAddiction',
        ]
        
        all_queries = []
        product = display_name.lower()
        
        for subreddit in subreddits:
            try:
                posts = self._search_reddit(subreddit, product)
                queries = [post['title'] for post in posts if self._is_valid_reddit_query(post['title'])]
                all_queries.extend(queries)
                logger.debug(f"r/{subreddit} search for '{product}' -> {len(queries)} valid queries")
                
                # Rate limiting
                self._rate_limit()
                
            except Exception as e:
                logger.warning(f"Failed to search r/{subreddit} for '{product}': {e}")
                continue
        
        # Global Reddit search as fallback (catches r/india, r/IndianBeautyDeals, etc.)
        try:
            global_url = f"https://www.reddit.com/search.json"
            params = {'q': f'{product} india', 'sort': 'relevance', 'limit': 25}
            response = self.session.get(global_url, params=params, timeout=15)
            if response.status_code == 200:
                data = response.json()
                for child in data.get('data', {}).get('children', []):
                    title = child.get('data', {}).get('title', '')
                    if self._is_valid_reddit_query(title):
                        all_queries.append(title)
                logger.debug(f"Global Reddit search for '{product} india' added queries")
            self._rate_limit()
        except Exception as e:
            logger.warning(f"Global Reddit search failed: {e}")
        
        return all_queries

    def _search_reddit(self, subreddit: str, query: str) -> List[Dict]:
        """
        Search a subreddit for posts containing the query.
        
        Uses Reddit's public JSON API (no auth needed).
        """
        url = f"https://www.reddit.com/r/{subreddit}/search.json"
        params = {
            'q': query,
            'restrict_sr': 1,
            'sort': 'relevance',
            'limit': 25
        }
        
        try:
            response = self.session.get(url, params=params, timeout=15)
            response.raise_for_status()
            
            data = response.json()
            posts = []
            
            if 'data' in data and 'children' in data['data']:
                for child in data['data']['children']:
                    if 'data' in child:
                        post_data = child['data']
                        posts.append({
                            'title': post_data.get('title', ''),
                            'score': post_data.get('score', 0),
                            'num_comments': post_data.get('num_comments', 0)
                        })
            
            return posts
            
        except requests.RequestException as e:
            logger.warning(f"Reddit search failed for r/{subreddit} '{query}': {e}")
            return []
        except json.JSONDecodeError as e:
            logger.warning(f"Failed to parse Reddit response for r/{subreddit} '{query}': {e}")
            return []

    def _is_valid_reddit_query(self, title: str) -> bool:
        """
        Check if a Reddit post title is a valid query.
        
        Filters out low-quality posts, spam, etc.
        """
        if not title or len(title) < 10 or len(title) > 200:
            return False
        
        title_lower = title.lower()
        
        # Skip obvious spam/junk
        spam_indicators = [
            '[deleted]', '[removed]', 'http', 'www.', '.com', '.in',
            'upvote', 'downvote', 'karma', 'gold', 'silver', 'award'
        ]
        
        if any(indicator in title_lower for indicator in spam_indicators):
            return False
        
        # Skip pure announcements/meta posts
        meta_indicators = [
            'announcement', 'mod post', 'moderator', 'rule', 'banned',
            'welcome to', 'new to', 'joining', 'introduction'
        ]
        
        if any(indicator in title_lower for indicator in meta_indicators):
            return False
        
        # Must look like a question or request
        question_indicators = [
            '?', 'help', 'suggest', 'recommend', 'advice', 'opinion',
            'best', 'good', 'which', 'what', 'how', 'should i',
            'looking for', 'need', 'want', 'anyone', 'please',
            'review', 'experience', 'thoughts'
        ]
        
        return any(indicator in title_lower for indicator in question_indicators)

    def _generate_people_also_ask(self, category_profile) -> List[str]:
        """
        Generate "People Also Ask" style queries using known brands.
        
        Uses brands from the registry to create comparison and evaluation queries.
        Target: 50-100 queries.
        """
        
        display_name = category_profile.prompt_display_name or category_profile.name
        product = display_name.lower()
        
        # Load known brands from registry
        known_brands = self._load_known_brands(category_profile)
        
        # Take top 15 brands by frequency/relevance (if available)
        top_brands = known_brands[:15]
        
        queries = []
        
        # Single brand evaluation queries
        brand_templates = [
            "Is {brand} {product} good?",
            "Why is {brand} so popular?",
            "{brand} {product} review",
            "Is {brand} worth it?",
            "Problems with {brand}",
            "{brand} side effects",
            "Best {brand} {product}",
            "{brand} vs other brands"
        ]
        
        for brand in top_brands:
            for template in brand_templates[:3]:  # Limit to avoid explosion
                query = template.format(brand=brand, product=product)
                queries.append(query)
        
        # Brand comparison queries (top 10 brands)
        comparison_brands = top_brands[:10]
        for i in range(len(comparison_brands)):
            for j in range(i + 1, min(i + 4, len(comparison_brands))):  # Compare with next 3
                brand_a = comparison_brands[i]
                brand_b = comparison_brands[j]
                
                comparisons = [
                    f"{brand_a} vs {brand_b} which is better?",
                    f"{brand_a} or {brand_b} for {product}?",
                    f"Compare {brand_a} and {brand_b}"
                ]
                
                queries.extend(comparisons[:1])  # Take first one to avoid too many
        
        return queries

    def _load_known_brands(self, category_profile) -> List[str]:
        """
        Load known brands from the brand registry.
        """
        # Try to load from brand registry file
        registry_slug = category_profile.brand_registry_slug
        registry_file = Path(settings.BASE_DIR) / 'app' / 'shared' / 'data' / 'categories' / f'{registry_slug}.json'
        
        brands = []
        
        if registry_file.exists():
            try:
                with open(registry_file, 'r', encoding='utf-8') as f:
                    registry_data = json.load(f)
                
                brands = list(registry_data.get('brands', {}).keys())
                logger.debug(f"Loaded {len(brands)} brands from registry {registry_file}")
                
            except Exception as e:
                logger.warning(f"Failed to load brand registry {registry_file}: {e}")
        
        # Fallback: use brands from category profile
        if not brands and category_profile.known_brands:
            brands = category_profile.known_brands
            logger.debug(f"Using {len(brands)} brands from category profile")
        
        return brands

    def _deduplicate_queries(self, queries: List[str]) -> List[str]:
        """
        Deduplicate queries using normalized text comparison.
        
        Removes exact duplicates and near-duplicates that differ only 
        in punctuation, case, or minor wording.
        """
        seen_normalized = set()
        deduplicated = []
        
        for query in queries:
            if not query or len(query.strip()) < 5:
                continue
                
            normalized = self._normalize_query(query)
            
            if normalized not in seen_normalized:
                seen_normalized.add(normalized)
                deduplicated.append(query.strip())
        
        return deduplicated

    def _normalize_query(self, query: str) -> str:
        """
        Normalize query for deduplication.
        
        Converts to lowercase, removes punctuation, removes extra spaces.
        """
        # Convert to lowercase
        normalized = query.lower()
        
        # Remove punctuation except apostrophes
        normalized = re.sub(r"[^\w\s']", '', normalized)
        
        # Remove extra spaces
        normalized = re.sub(r'\s+', ' ', normalized)
        
        return normalized.strip()

    def _rate_limit(self):
        """
        Enforce rate limiting between requests.
        """
        current_time = time.time()
        elapsed = current_time - self.last_request_time
        
        if elapsed < self.request_delay:
            sleep_time = self.request_delay - elapsed
            time.sleep(sleep_time)
        
        self.last_request_time = time.time()

    def get_cache_info(self, slug: str) -> Optional[Dict]:
        """
        Get cache information for a category.
        
        Returns cache metadata if available, None if not cached.
        """
        cache_file = self.cache_dir / f'{slug}.json'
        
        if not cache_file.exists():
            return None
        
        try:
            with open(cache_file, 'r', encoding='utf-8') as f:
                cache_data = json.load(f)
            
            return {
                'cache_file': str(cache_file),
                'mined_at': cache_data.get('mined_at'),
                'query_count': len(cache_data.get('queries', [])),
                'sources': cache_data.get('sources', {}),
                'total_before_dedup': cache_data.get('total_before_dedup', 0)
            }
            
        except Exception as e:
            logger.warning(f"Failed to read cache info for {slug}: {e}")
            return None

    def clear_cache(self, slug: Optional[str] = None):
        """
        Clear query cache.
        
        Args:
            slug: If provided, clear cache for specific category.
                  If None, clear all cache files.
        """
        if slug:
            cache_file = self.cache_dir / f'{slug}.json'
            if cache_file.exists():
                cache_file.unlink()
                logger.info(f"Cleared cache for {slug}")
        else:
            for cache_file in self.cache_dir.glob('*.json'):
                cache_file.unlink()
            logger.info("Cleared all query caches")