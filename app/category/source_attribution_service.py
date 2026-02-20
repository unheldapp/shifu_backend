"""
Source Attribution Service — The WHY Layer.

Extracts and analyzes citation sources to answer "Why does AI recommend this brand?"

This transforms output from:
  "CeraVe is mentioned 45% of the time"

To:
  "AI recommends CeraVe because it's cited in 18 Healthline articles,
   14 WebMD articles, and won the 2024 Allure Best of Beauty award.

   Your brand has 0 Healthline citations, 0 awards, and 2 Reddit threads
   (vs competitor's 12).

   ACTION: Get featured on Healthline, apply for Allure awards,
   seed Reddit r/SkincareAddiction."

Key Outputs:
    1. Brand source profile (which domains cite them)
    2. Source authority analysis (Healthline = high, random blog = low)
    3. Source gap analysis (competitor has X, you have 0)
    4. Content playbook (get cited on Healthline, win awards)

Usage:
    service = SourceAttributionService()

    # Analyze brand sources
    profile = service.analyze_brand_sources(scan, 'CeraVe')

    # Gap analysis
    gaps = service.get_source_gap_analysis(scan, 'ClayCo', 'CeraVe')

    # Content playbook
    playbook = service.generate_content_playbook(scan, 'ClayCo')
"""

import logging
import re
from collections import defaultdict, Counter
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import urlparse

from django.db.models import Count, Q

from app.category.models import (
    CategoryScan,
    CategoryScanExecution,
    CategoryBrandMention,
    CategoryBrandIndex,
)
from app.intelligence.models import CitationExtract, ResponseIntelligence

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Domain Authority Database
# ---------------------------------------------------------------------------

DOMAIN_AUTHORITY = {
    # Medical/Scientific (90-100)
    'mayoclinic.org': 100,
    'nih.gov': 100,
    'clevelandclinic.org': 95,
    'webmd.com': 95,
    'healthline.com': 95,
    'medicalnewstoday.com': 90,
    'health.harvard.edu': 100,
    'hopkinsmedicine.org': 100,

    # Beauty/Lifestyle Publishers (70-90)
    'allure.com': 85,
    'vogue.com': 85,
    'elle.com': 85,
    'byrdie.com': 80,
    'instyle.com': 80,
    'glamour.com': 80,
    'cosmopolitan.com': 75,
    'refinery29.com': 75,
    'marieclaire.com': 75,

    # Consumer Reviews (60-80)
    'consumerreports.org': 85,
    'wirecutter.com': 80,
    'goodhousekeeping.com': 75,
    'reviewed.com': 70,
    'bestproducts.com': 70,

    # Social/Community (40-70)
    'reddit.com': 60,
    'youtube.com': 55,
    'tiktok.com': 45,
    'quora.com': 50,
    'pinterest.com': 45,

    # E-commerce (30-60)
    'amazon.com': 50,
    'target.com': 45,
    'ulta.com': 45,
    'sephora.com': 50,
    'walmart.com': 40,

    # News/Business (60-90)
    'nytimes.com': 90,
    'wsj.com': 90,
    'forbes.com': 75,
    'businessinsider.com': 70,
    'cnn.com': 85,
    'bbc.com': 90,

    # Beauty/Skincare Specialized (70-85)
    'beautypedia.com': 80,
    'paulaschoice.com': 75,
    'skincareedit.com': 70,
    'dermstore.com': 75,
}

# Source type classification
SOURCE_TYPES = {
    'medical': [
        'nih.gov', 'mayoclinic.org', 'webmd.com', 'healthline.com',
        'medicalnewstoday.com', 'health.harvard.edu', 'clevelandclinic.org',
        'hopkinsmedicine.org',
    ],
    'beauty_publisher': [
        'allure.com', 'vogue.com', 'elle.com', 'byrdie.com', 'instyle.com',
        'glamour.com', 'cosmopolitan.com', 'refinery29.com', 'marieclaire.com',
    ],
    'consumer_review': [
        'consumerreports.org', 'wirecutter.com', 'goodhousekeeping.com',
        'reviewed.com', 'bestproducts.com',
    ],
    'social': [
        'reddit.com', 'youtube.com', 'tiktok.com', 'quora.com', 'pinterest.com',
    ],
    'ecommerce': [
        'amazon.com', 'target.com', 'ulta.com', 'sephora.com', 'walmart.com',
    ],
    'news': [
        'nytimes.com', 'wsj.com', 'forbes.com', 'businessinsider.com',
        'cnn.com', 'bbc.com',
    ],
    'beauty_specialized': [
        'beautypedia.com', 'paulaschoice.com', 'skincareedit.com', 'dermstore.com',
    ],
}

# Default authority score for unknown domains
DEFAULT_AUTHORITY = 30


# ---------------------------------------------------------------------------
# Service
# ---------------------------------------------------------------------------

class SourceAttributionService:
    """
    Source attribution analysis — the WHY layer.

    Extracts and analyzes citation sources to answer:
    "Why does AI recommend this brand?"
    """

    # ==================================================================
    # PUBLIC: Parse and extract citations
    # ==================================================================

    def store_citations_in_intelligence(
        self,
        scan: CategoryScan,
        execution_id: str = None
    ) -> Dict[str, Any]:
        """
        Store citation extracts in CitationExtract model when ResponseIntelligence exists.
        
        Args:
            scan: CategoryScan instance
            execution_id: Optional specific execution to process
            
        Returns:
            Stats about citations stored
        """
        executions_query = CategoryScanExecution.objects.filter(
            scan=scan,
            status='completed',
        )
        
        if execution_id:
            executions_query = executions_query.filter(id=execution_id)
            
        executions = executions_query.select_related('samplingpromptexecution__intelligence')
        
        citations_stored = 0
        executions_processed = 0
        executions_with_intelligence = 0
        
        for execution in executions:
            # Check if this execution has associated ResponseIntelligence
            try:
                if hasattr(execution, 'samplingpromptexecution') and hasattr(execution.samplingpromptexecution, 'intelligence'):
                    response_intelligence = execution.samplingpromptexecution.intelligence
                    executions_with_intelligence += 1
                else:
                    continue  # Skip if no ResponseIntelligence
            except:
                continue
                
            executions_processed += 1
            metadata = execution.metadata or {}
            citations = metadata.get('citations', [])
            
            if not citations:
                continue
                
            response_text = execution.response_text or ''
            
            # Get brand mentions for this execution to associate citations
            brand_mentions = CategoryBrandMention.objects.filter(execution=execution)
            mentioned_brands = {mention.brand_name.lower() for mention in brand_mentions}
            
            for position, url in enumerate(citations):
                domain = self._extract_domain(url)
                if not domain:
                    continue
                    
                # Try to extract context sentence and anchor text
                context_sentence, anchor_text = self._extract_citation_context(response_text, url)
                
                # Try to associate with a mentioned brand
                cited_brand = self._associate_citation_with_brand(
                    context_sentence or response_text, mentioned_brands
                )
                
                # Determine citation type
                citation_type = self._classify_citation_type(url, anchor_text, context_sentence)
                
                # Store in CitationExtract
                try:
                    citation_extract, created = CitationExtract.objects.get_or_create(
                        response_intelligence=response_intelligence,
                        url=url,
                        position_in_response=position,
                        defaults={
                            'domain': domain,
                            'anchor_text': anchor_text,
                            'context_sentence': context_sentence,
                            'cited_brand': cited_brand,
                            'citation_type': citation_type,
                        }
                    )
                    if created:
                        citations_stored += 1
                except Exception as e:
                    logger.warning(f"Failed to store citation {url}: {e}")
                    
        return {
            'executions_processed': executions_processed,
            'executions_with_intelligence': executions_with_intelligence,
            'citations_stored': citations_stored,
        }

    def _extract_citation_context(self, response_text: str, url: str) -> Tuple[str, str]:
        """Extract context sentence and anchor text for a citation."""
        if not response_text or not url:
            return '', ''
            
        # Look for the URL in the response text
        sentences = response_text.split('. ')
        context_sentence = ''
        anchor_text = ''
        
        for sentence in sentences:
            if url in sentence:
                context_sentence = sentence.strip()
                # Try to extract anchor text (text immediately before the URL)
                url_pos = sentence.find(url)
                if url_pos > 0:
                    before_url = sentence[:url_pos].strip()
                    # Get the last 3-5 words as potential anchor text
                    words = before_url.split()
                    if len(words) >= 2:
                        anchor_text = ' '.join(words[-3:])
                break
                
        return context_sentence[:500], anchor_text[:500]  # Limit lengths

    def _associate_citation_with_brand(self, text: str, mentioned_brands: Set[str]) -> str:
        """Try to associate a citation with a mentioned brand based on proximity."""
        if not text or not mentioned_brands:
            return ''
            
        text_lower = text.lower()
        
        # Look for brand names in the context
        for brand in mentioned_brands:
            if brand in text_lower:
                return brand.title()
                
        return ''

    def _classify_citation_type(self, url: str, anchor_text: str, context: str) -> str:
        """Classify the type of citation based on URL and context."""
        if not url:
            return 'reference'
            
        domain = self._extract_domain(url) or ''
        
        # Check for study/academic citations
        if any(keyword in domain for keyword in ['nih.gov', 'pubmed', 'ncbi', 'scholar.google']):
            return 'study_citation'
            
        # Check for direct product links
        if any(keyword in domain for keyword in ['amazon.com', 'target.com', 'ulta.com', 'sephora.com']):
            return 'direct_link'
            
        # Check context for study references
        if context and any(keyword in context.lower() for keyword in ['study', 'research', 'clinical', 'trial']):
            return 'study_citation'
            
        # Check for source mentions
        if anchor_text or context:
            text = (anchor_text + ' ' + context).lower()
            if any(keyword in text for keyword in ['according to', 'source', 'report', 'article']):
                return 'source_mention'
                
        return 'reference'

    def extract_citations_from_executions(
        self,
        scan: CategoryScan,
    ) -> Dict[str, Any]:
        """
        Extract all citations from scan executions (Perplexity only).

        Returns:
            {
                'total_executions': 250,
                'executions_with_citations': 180,
                'total_citations': 450,
                'unique_domains': 35,
                'citations_by_domain': {'healthline.com': 45, ...},
            }
        """
        executions = CategoryScanExecution.objects.filter(
            scan=scan,
            status='completed',
        )

        total_executions = executions.count()
        executions_with_citations = 0
        all_citations = []
        domain_counter = Counter()

        for execution in executions:
            metadata = execution.metadata or {}
            citations = metadata.get('citations', [])

            if citations:
                executions_with_citations += 1
                all_citations.extend(citations)

                # Count by domain
                for url in citations:
                    domain = self._extract_domain(url)
                    if domain:
                        domain_counter[domain] += 1

        return {
            'total_executions': total_executions,
            'executions_with_citations': executions_with_citations,
            'total_citations': len(all_citations),
            'unique_domains': len(domain_counter),
            'citations_by_domain': dict(domain_counter.most_common()),
        }

    def _extract_domain(self, url: str) -> Optional[str]:
        """Extract domain from URL, handling non-standard URLs gracefully."""
        if not url or not isinstance(url, str):
            return None
        
        url = url.strip()
        if not url:
            return None
            
        try:
            # Handle data: URLs
            if url.lower().startswith('data:'):
                return 'data'
            
            # Handle ftp: URLs  
            if url.lower().startswith('ftp:'):
                try:
                    parsed = urlparse(url)
                    domain = parsed.netloc or parsed.path
                    if domain.startswith('www.'):
                        domain = domain[4:]
                    return domain.lower() if domain else 'ftp'
                except:
                    return 'ftp'
            
            # Handle javascript: URLs
            if url.lower().startswith('javascript:'):
                return 'javascript'
            
            # Handle mailto: URLs
            if url.lower().startswith('mailto:'):
                try:
                    email_part = url[7:]  # Remove 'mailto:'
                    if '@' in email_part:
                        return email_part.split('@')[-1].lower()
                    return 'email'
                except:
                    return 'email'
                    
            # Handle tel: URLs
            if url.lower().startswith('tel:'):
                return 'telephone'
                
            # Handle file: URLs
            if url.lower().startswith('file:'):
                return 'file'
            
            # Add protocol if missing for standard URLs
            if not url.lower().startswith(('http://', 'https://')):
                # Check if it looks like a domain
                if '.' in url and not url.startswith('/'):
                    url = 'https://' + url
                else:
                    return None
                    
            parsed = urlparse(url)
            domain = parsed.netloc or parsed.path
            
            # Handle malformed URLs where netloc is empty
            if not domain and parsed.path:
                # Try to extract domain from path
                path_parts = parsed.path.split('/')
                if path_parts and '.' in path_parts[0]:
                    domain = path_parts[0]
            
            if not domain:
                return None
                
            # Remove www. prefix
            if domain.startswith('www.'):
                domain = domain[4:]
                
            # Remove port if present
            if ':' in domain:
                domain = domain.split(':')[0]
                
            # Basic domain validation
            if '.' not in domain or len(domain) < 3:
                return None
                
            return domain.lower()
            
        except Exception as e:
            logger.debug(f"Failed to parse URL '{url}': {e}")
            return None

    def _normalize_url(self, url: str) -> str:
        """Normalize URL for deduplication."""
        try:
            parsed = urlparse(url)
            # Remove query params and fragments
            normalized = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
            # Remove trailing slash
            return normalized.rstrip('/')
        except Exception:
            return url

    # ==================================================================
    # PUBLIC: Domain authority and classification
    # ==================================================================

    def compute_source_authority(self, domain: str) -> int:
        """
        Score source authority (0-100).

        Medical/Scientific (90-100):
          - mayoclinic.org, nih.gov, webmd.com, healthline.com

        Beauty Publishers (70-90):
          - allure.com, vogue.com, byrdie.com

        Consumer Reviews (60-80):
          - consumerreports.org, wirecutter.com

        Social/Community (40-70):
          - reddit.com, youtube.com

        E-commerce (30-60):
          - amazon.com, target.com

        Default: 30
        """
        domain_lower = domain.lower()
        return DOMAIN_AUTHORITY.get(domain_lower, DEFAULT_AUTHORITY)

    def classify_source_type(self, domain: str) -> str:
        """
        Classify source by type.

        Returns one of:
          - medical
          - beauty_publisher
          - consumer_review
          - social
          - ecommerce
          - news
          - beauty_specialized
          - other
        """
        domain_lower = domain.lower()

        for source_type, domains in SOURCE_TYPES.items():
            if domain_lower in domains:
                return source_type

        return 'other'

    # ==================================================================
    # PUBLIC: Brand source profile analysis
    # ==================================================================

    def analyze_brand_sources(
        self,
        scan: CategoryScan,
        brand_name: str,
    ) -> Dict[str, Any]:
        """
        Analyze all sources that cite a brand.

        Returns:
            {
                'brand': 'CeraVe',
                'total_citations': 47,
                'unique_domains': 12,
                'avg_authority_score': 82.5,
                'source_distribution': {
                    'medical': 32,
                    'beauty_publisher': 8,
                    'consumer_review': 4,
                    'social': 3,
                },
                'top_sources': [
                    {
                        'domain': 'healthline.com',
                        'citations': 18,
                        'authority_score': 95,
                        'type': 'medical',
                        'sample_urls': [...],
                    }
                ],
            }
        """
        # Get all executions where this brand was mentioned
        mentions = CategoryBrandMention.objects.filter(
            scan=scan,
            brand_name__iexact=brand_name,
        ).select_related('execution')

        if not mentions.exists():
            return {
                'brand': brand_name,
                'error': f'No mentions found for brand "{brand_name}"',
            }

        execution_ids = [m.execution_id for m in mentions]

        # Get citations from those executions
        executions = CategoryScanExecution.objects.filter(
            id__in=execution_ids,
            status='completed',
        )

        domain_citations: Dict[str, List[str]] = defaultdict(list)
        source_type_counts = Counter()
        authority_scores = []

        for execution in executions:
            metadata = execution.metadata or {}
            citations = metadata.get('citations', [])

            for url in citations:
                domain = self._extract_domain(url)
                if domain:
                    domain_citations[domain].append(url)

                    # Classify and score
                    source_type = self.classify_source_type(domain)
                    authority = self.compute_source_authority(domain)

                    source_type_counts[source_type] += 1
                    authority_scores.append(authority)

        total_citations = sum(len(urls) for urls in domain_citations.values())
        unique_domains = len(domain_citations)
        avg_authority = (
            sum(authority_scores) / len(authority_scores)
            if authority_scores else 0
        )

        # Build top sources list
        top_sources = []
        for domain, urls in sorted(
            domain_citations.items(),
            key=lambda x: -len(x[1])
        )[:10]:  # Top 10 domains
            top_sources.append({
                'domain': domain,
                'citations': len(urls),
                'authority_score': self.compute_source_authority(domain),
                'type': self.classify_source_type(domain),
                'sample_urls': urls[:3],  # First 3 URLs
            })

        return {
            'brand': brand_name,
            'total_citations': total_citations,
            'unique_domains': unique_domains,
            'avg_authority_score': round(avg_authority, 1),
            'source_distribution': dict(source_type_counts),
            'top_sources': top_sources,
        }

    # ==================================================================
    # PUBLIC: Source gap analysis
    # ==================================================================

    def get_source_gap_analysis(
        self,
        scan: CategoryScan,
        brand_name: str,
        competitor_name: str,
    ) -> Dict[str, Any]:
        """
        Compare source profiles between brands.

        Returns:
            {
                'brand': 'ClayCo',
                'competitor': 'CeraVe',
                'gaps': [
                    {
                        'domain': 'healthline.com',
                        'competitor_citations': 18,
                        'your_citations': 0,
                        'authority_score': 95,
                        'gap_severity': 'critical',
                        'insight': 'CeraVe has 18 Healthline citations. You have 0...',
                    }
                ],
                'strengths': [
                    {
                        'domain': 'reddit.com',
                        'your_citations': 15,
                        'competitor_citations': 12,
                        'insight': 'You have stronger Reddit backing...',
                    }
                ],
            }
        """
        your_profile = self.analyze_brand_sources(scan, brand_name)
        comp_profile = self.analyze_brand_sources(scan, competitor_name)

        if 'error' in your_profile or 'error' in comp_profile:
            return {
                'error': 'One or both brands not found in scan'
            }

        # Build domain citation maps
        your_domains = {
            src['domain']: src['citations']
            for src in your_profile.get('top_sources', [])
        }
        comp_domains = {
            src['domain']: src['citations']
            for src in comp_profile.get('top_sources', [])
        }

        all_domains = set(your_domains.keys()) | set(comp_domains.keys())

        gaps = []
        strengths = []

        # Get response counts for normalization
        your_response_count = self._get_brand_response_count(scan, brand_name)
        comp_response_count = self._get_brand_response_count(scan, competitor_name)
        
        for domain in all_domains:
            your_count = your_domains.get(domain, 0)
            comp_count = comp_domains.get(domain, 0)
            authority = self.compute_source_authority(domain)
            source_type = self.classify_source_type(domain)

            # Normalize citation counts by response volume
            your_citation_rate = your_count / max(your_response_count, 1) * 100
            comp_citation_rate = comp_count / max(comp_response_count, 1) * 100

            # Gap: competitor has higher citation rate (normalized for response volume)
            if comp_citation_rate > your_citation_rate and comp_count >= 3:
                gap_severity = self._classify_gap_severity_normalized(
                    your_citation_rate, comp_citation_rate, authority
                )

                gaps.append({
                    'domain': domain,
                    'competitor_citations': comp_count,
                    'your_citations': your_count,
                    'competitor_citation_rate': round(comp_citation_rate, 2),
                    'your_citation_rate': round(your_citation_rate, 2),
                    'authority_score': authority,
                    'type': source_type,
                    'gap_severity': gap_severity,
                    'insight': self._generate_gap_insight_normalized(
                        domain, your_count, comp_count, your_citation_rate, comp_citation_rate, 
                        competitor_name, authority
                    ),
                })

            # Strength: you have more citations than competitor
            elif your_count > comp_count and your_count >= 3:
                strengths.append({
                    'domain': domain,
                    'your_citations': your_count,
                    'competitor_citations': comp_count,
                    'authority_score': authority,
                    'type': source_type,
                    'insight': self._generate_strength_insight(
                        domain, your_count, comp_count
                    ),
                })

        # Sort gaps by severity and authority
        gaps.sort(key=lambda x: (
            {'critical': 0, 'high': 1, 'medium': 2, 'low': 3}[x['gap_severity']],
            -x['authority_score']
        ))

        # Sort strengths by citation count
        strengths.sort(key=lambda x: -x['your_citations'])

        return {
            'brand': brand_name,
            'competitor': competitor_name,
            'gaps': gaps[:10],  # Top 10 gaps
            'strengths': strengths[:5],  # Top 5 strengths
        }

    def _get_brand_response_count(self, scan: CategoryScan, brand_name: str) -> int:
        """Get total number of responses mentioning this brand."""
        return CategoryBrandMention.objects.filter(
            scan=scan,
            brand_name__iexact=brand_name
        ).count()

    def _classify_gap_severity(
        self,
        your_count: int,
        comp_count: int,
        authority: int,
    ) -> str:
        """Classify gap severity based on citation difference and authority."""
        gap = comp_count - your_count

        # Critical: high-authority source with large gap
        if authority >= 85 and gap >= 10:
            return 'critical'
        if authority >= 90 and your_count == 0:
            return 'critical'

        # High: high-authority with medium gap, or medium-authority with large gap
        if authority >= 75 and gap >= 5:
            return 'high'
        if authority >= 60 and gap >= 15:
            return 'high'

        # Medium
        if gap >= 5:
            return 'medium'

        return 'low'

    def _classify_gap_severity_normalized(
        self,
        your_rate: float,
        comp_rate: float,
        authority: int,
    ) -> str:
        """Classify gap severity based on normalized citation rates and authority."""
        gap = comp_rate - your_rate

        # Critical: high-authority source with large rate gap
        if authority >= 85 and gap >= 5.0:
            return 'critical'
        if authority >= 90 and your_rate == 0:
            return 'critical'

        # High: high-authority with medium gap, or medium-authority with large gap
        if authority >= 75 and gap >= 2.0:
            return 'high'
        if authority >= 60 and gap >= 8.0:
            return 'high'

        # Medium
        if gap >= 2.0:
            return 'medium'

        return 'low'

    def _generate_gap_insight(
        self,
        domain: str,
        your_count: int,
        comp_count: int,
        competitor: str,
        authority: int,
    ) -> str:
        """Generate actionable insight for a source gap."""
        if your_count == 0:
            return (
                f"{competitor} has {comp_count} citations on {domain} "
                f"(authority: {authority}/100). You have zero. "
                f"Get featured on {domain}."
            )
        else:
            gap = comp_count - your_count
            return (
                f"{competitor} has {comp_count} citations on {domain}, "
                f"you have {your_count} (gap: {gap}). "
                f"Increase {domain} presence."
            )

    def _generate_gap_insight_normalized(
        self,
        domain: str,
        your_count: int,
        comp_count: int,
        your_rate: float,
        comp_rate: float,
        competitor: str,
        authority: int,
    ) -> str:
        """Generate actionable insight for a source gap using normalized rates."""
        if your_count == 0:
            return (
                f"{competitor} has {comp_count} citations on {domain} "
                f"({comp_rate}% citation rate, authority: {authority}/100). "
                f"You have zero. Get featured on {domain}."
            )
        else:
            rate_gap = comp_rate - your_rate
            return (
                f"{competitor} has {comp_rate}% citation rate on {domain} "
                f"({comp_count} citations), you have {your_rate}% "
                f"({your_count} citations). Rate gap: {rate_gap:.1f}%. "
                f"Increase {domain} presence."
            )

    def _generate_strength_insight(
        self,
        domain: str,
        your_count: int,
        comp_count: int,
    ) -> str:
        """Generate insight for a strength."""
        advantage = your_count - comp_count
        return (
            f"You have stronger {domain} backing: {your_count} citations "
            f"vs competitor's {comp_count} (+{advantage}). Double down here."
        )

    # ==================================================================
    # PUBLIC: Content playbook generation
    # ==================================================================

    def generate_content_playbook(
        self,
        scan: CategoryScan,
        brand_name: str,
        top_competitors: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Generate actionable content recommendations.

        Args:
            scan: CategoryScan instance
            brand_name: Brand to analyze
            top_competitors: Optional list of competitor names.
                             If None, uses top 3 competitors from brand index.

        Returns:
            {
                'brand': 'ClayCo',
                'recommendations': [
                    {
                        'priority': 'critical',
                        'action': 'Get featured on Healthline',
                        'rationale': '...',
                        'how': [...],
                        'estimated_impact': 'high',
                    }
                ],
            }
        """
        # Get top competitors if not provided
        if not top_competitors:
            brand_indices = CategoryBrandIndex.objects.filter(
                scan=scan,
            ).exclude(
                brand_name__iexact=brand_name
            ).order_by('-mention_rate')[:3]

            top_competitors = [bi.brand_name for bi in brand_indices]

        if not top_competitors:
            return {
                'brand': brand_name,
                'error': 'No competitors found to compare against',
            }

        # Aggregate gaps across all competitors
        all_gaps = []
        for competitor in top_competitors:
            gap_analysis = self.get_source_gap_analysis(
                scan, brand_name, competitor
            )
            if 'gaps' in gap_analysis:
                all_gaps.extend(gap_analysis['gaps'])

        # Get response volume for normalization
        your_response_count = self._get_brand_response_count(scan, brand_name)
        
        competitor_response_counts = {}
        for competitor in top_competitors:
            competitor_response_counts[competitor] = self._get_brand_response_count(scan, competitor)

        # Deduplicate by domain (keep highest severity)
        domain_gaps: Dict[str, Dict] = {}
        for gap in all_gaps:
            domain = gap['domain']
            if domain not in domain_gaps:
                domain_gaps[domain] = gap
            else:
                # Keep higher severity
                existing = domain_gaps[domain]
                if self._gap_priority_score(gap) < self._gap_priority_score(existing):
                    domain_gaps[domain] = gap

        # Generate recommendations
        recommendations = []

        for gap in sorted(
            domain_gaps.values(),
            key=lambda x: (
                self._gap_priority_score(x),
                -x['authority_score']
            )
        )[:10]:  # Top 10 recommendations

            domain = gap['domain']
            authority = gap['authority_score']
            source_type = gap['type']
            severity = gap['gap_severity']

            # Map severity to priority
            priority_map = {
                'critical': 'critical',
                'high': 'high',
                'medium': 'medium',
                'low': 'low',
            }

            recommendation = {
                'priority': priority_map[severity],
                'action': self._generate_action(domain, source_type),
                'rationale': gap['insight'],
                'how': self._generate_how_to(domain, source_type),
                'estimated_impact': self._estimate_impact(authority, severity),
                'difficulty': self._estimate_difficulty(source_type),
            }

            recommendations.append(recommendation)

        return {
            'brand': brand_name,
            'competitors_analyzed': top_competitors,
            'recommendations': recommendations,
        }

    def _gap_priority_score(self, gap: Dict) -> int:
        """Convert gap severity to numeric priority (lower = higher priority)."""
        return {'critical': 0, 'high': 1, 'medium': 2, 'low': 3}[gap['gap_severity']]

    def _generate_action(self, domain: str, source_type: str) -> str:
        """Generate action item based on domain and type."""
        if source_type == 'medical':
            return f"Get featured on {domain}"
        elif source_type == 'beauty_publisher':
            if 'allure' in domain:
                return "Win Allure Best of Beauty award"
            return f"Get reviewed by {domain}"
        elif source_type == 'social':
            if 'reddit' in domain:
                return "Seed Reddit r/SkincareAddiction"
            elif 'youtube' in domain:
                return "Get YouTube creator reviews"
            elif 'tiktok' in domain:
                return "Seed TikTok product reviews"
            return f"Build presence on {domain}"
        elif source_type == 'consumer_review':
            return f"Get tested by {domain}"
        else:
            return f"Increase visibility on {domain}"

    def _generate_how_to(self, domain: str, source_type: str) -> List[str]:
        """Generate tactical steps."""
        if source_type == 'medical':
            return [
                f"Pitch product reviews to {domain} editors",
                "Offer dermatologist quotes for articles",
                "Provide samples for testing",
                "Sponsor 'Best of' roundups",
            ]
        elif source_type == 'beauty_publisher':
            if 'allure' in domain:
                return [
                    "Apply for Allure Best of Beauty 2026",
                    "Submit product samples to beauty editors",
                    "Pitch unique product angles",
                ]
            return [
                f"Reach out to {domain} beauty editors",
                "Offer exclusive previews of new products",
                "Sponsor gift guides",
            ]
        elif source_type == 'social':
            if 'reddit' in domain:
                return [
                    "Engage authentically (no spam)",
                    "Answer skincare questions",
                    "Share before/after results",
                    "Host AMA with brand founders",
                ]
            elif 'youtube' in domain:
                return [
                    "Send PR packages to beauty creators",
                    "Sponsor review videos",
                    "Partner with micro-influencers",
                ]
            return [
                "Build community presence",
                "Engage with existing conversations",
                "Share user-generated content",
            ]
        return ["Research best practices", "Build relationships", "Create targeted content"]

    def _estimate_impact(self, authority: int, severity: str) -> str:
        """Estimate impact of addressing this gap."""
        if severity in ['critical', 'high'] and authority >= 85:
            return 'very high'
        elif severity in ['critical', 'high']:
            return 'high'
        elif severity == 'medium':
            return 'medium'
        else:
            return 'low'

    def _estimate_difficulty(self, source_type: str) -> str:
        """Estimate difficulty of addressing this gap."""
        if source_type == 'medical':
            return 'medium'  # Requires relationship-building but achievable
        elif source_type == 'beauty_publisher':
            return 'low'  # Often accept pitches and samples
        elif source_type == 'social':
            return 'low'  # Direct community engagement
        else:
            return 'medium'

    # ==================================================================
    # PUBLIC: Get scan-wide source attribution summary
    # ==================================================================

    def get_scan_source_summary(
        self,
        scan: CategoryScan,
    ) -> Dict[str, Any]:
        """
        Get overall source attribution summary for a scan.

        Returns brand source profiles for all brands in the scan.
        """
        brand_indices = CategoryBrandIndex.objects.filter(scan=scan).order_by('-mention_rate')[:20]

        brand_profiles = []
        for bi in brand_indices:
            profile = self.analyze_brand_sources(scan, bi.brand_name)
            if 'error' not in profile:
                brand_profiles.append(profile)

        citation_stats = self.extract_citations_from_executions(scan)

        return {
            'scan_id': str(scan.id),
            'citation_stats': citation_stats,
            'brand_profiles': brand_profiles,
        }
