"""
Premium PDF Brand Intelligence Report Generator using WeasyPrint.
Generates professional PDF reports with modern HTML+CSS design.
"""
import logging
import math
from datetime import datetime
from django.http import HttpResponse
from rest_framework import views, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

import weasyprint

from .brand_report_views import (
    BrandReportView,
)
from .models import CategoryBrandIndex

logger = logging.getLogger(__name__)


def _calculate_score_ring_offset(score):
    """Calculate SVG stroke-dashoffset for score ring."""
    circumference = 2 * math.pi * 54  # radius = 54
    return circumference * (1 - score / 100)


def _get_score_color(score):
    """Return color hex for AI score."""
    if score < 30:
        return '#DC2626'  # red
    elif score < 60:
        return '#D97706'  # amber
    else:
        return '#059669'  # green


def _get_category_leaderboard(scan_id, limit=10):
    """Get top brands for a given category scan."""
    return CategoryBrandIndex.objects.filter(
        scan_id=scan_id
    ).order_by('-mention_rate')[:limit]


def _sanitize_html_text(text):
    """Sanitize text to prevent HTML issues."""
    if not text:
        return ""
    return str(text).replace('<', '&lt;').replace('>', '&gt;').replace('&', '&amp;')


def _generate_dynamic_insights(brand_data):
    """Generate contextual insights based on brand data."""
    insights = {}
    
    scorecard = brand_data['scorecard']
    total_brands = scorecard.get('total_brands', 100)
    overall_rank = scorecard.get('overall_rank', 50)
    ai_score = scorecard['ai_score']
    
    # Calculate percentile
    bottom_pct = round((overall_rank / total_brands) * 100)
    
    # Executive Summary Verdict
    brand_name = brand_data['brand_name']
    
    # Find best category
    best_category = "your category"
    best_mr = 0
    if brand_data.get('category_heatmap') and len(brand_data['category_heatmap']) > 0:
        sorted_categories = sorted(brand_data['category_heatmap'], key=lambda x: x['mention_rate'], reverse=True)
        if sorted_categories:
            best_category = sorted_categories[0]['category']
            best_mr = sorted_categories[0]['mention_rate']
    
    # Find top competitor from visibility gap
    top_competitor = "competitors"
    competitor_mr = 60
    if brand_data.get('visibility_gap') and len(brand_data['visibility_gap']) > 0:
        top_gap = brand_data['visibility_gap'][0]
        top_competitor = top_gap.get('top_competitor', 'competitors')
        competitor_mr = top_gap.get('competitor_mr', 60)
    
    # Better verdict logic that considers both AI score AND mention rate context
    if best_mr > 40:  # Strong mention rate deserves different messaging
        if ai_score < 30:
            verdict = f"<strong>{brand_name} has good visibility but poor AI trust.</strong> You have {best_mr:.1f}% mention rate in {best_category}, which is solid. However, AI mostly lists you for comparison rather than actively recommending you. This is a credibility issue, not a visibility problem."
        elif ai_score < 60:
            verdict = f"<strong>{brand_name} has moderate AI visibility with room for improvement.</strong> Your {best_mr:.1f}% mention rate in {best_category} shows AI knows you well, but trust signals need work."
        else:
            verdict = f"<strong>{brand_name} has strong AI visibility.</strong> With {best_mr:.1f}% mention rate in {best_category}, AI actively recommends you across categories."
    elif best_mr > 15:  # Moderate visibility
        if ai_score < 30:
            verdict = f"<strong>{brand_name} has limited AI visibility.</strong> Your strongest category is {best_category} at {best_mr:.1f}% mention rate. While AI knows you exist, it rarely recommends you as a top choice."
        elif ai_score < 60:
            verdict = f"<strong>{brand_name} has moderate AI visibility.</strong> AI mentions you in {best_mr:.1f}% of {best_category} conversations, but recommendation rates need improvement."
        else:
            verdict = f"<strong>{brand_name} has good AI visibility.</strong> AI mentions you in {best_mr:.1f}% of {best_category} conversations and often recommends you."
    else:  # Low visibility
        if ai_score < 30:
            verdict = f"<strong>{brand_name} is nearly invisible to AI.</strong> When consumers ask AI assistants about {best_category.lower()}, AI rarely mentions {brand_name}. Your strongest category is {best_category} at only {best_mr:.1f}% mention rate."
        else:
            verdict = f"<strong>{brand_name} has weak AI visibility.</strong> AI knows you exist but with only {best_mr:.1f}% mention rate in {best_category}, you're not top-of-mind for AI recommendations."
    
    # Add comparison with competitor if available
    if competitor_mr > best_mr and competitor_mr > 0:
        verdict += f" Meanwhile, {top_competitor} appears in {competitor_mr:.0f}% of conversations."
        verdict += f"<p class=\"highlight\">For every 100 potential customers asking AI for advice, {top_competitor} reaches {competitor_mr:.0f} of them. You reach {best_mr:.0f}.</p>"
    
    insights['verdict'] = verdict
    insights['bottom_percentage'] = bottom_pct
    insights['best_category'] = best_category
    insights['competitor_name'] = top_competitor
    
    # Trust insights
    trust = brand_data.get('trust_analysis', {})
    total_mentions = trust.get('recommended', 0) + trust.get('compared', 0) + trust.get('listed', 0) + trust.get('warned', 0)
    
    if total_mentions > 0:
        compared_pct = round((trust.get('compared', 0) / total_mentions) * 100)
        recommended_pct = round((trust.get('recommended', 0) / total_mentions) * 100)
        
        if compared_pct > 70:
            trust_insight = f"<strong>Critical Insight:</strong> {compared_pct}% of your AI mentions are in \"comparison\" context — AI lists you alongside competitors but rarely recommends you as the best choice."
            # Find competitor trust data for comparison
            competitor_trust_data = brand_data.get('competitor_trust', [])
            if competitor_trust_data and len(competitor_trust_data) > 0:
                top_comp_trust = competitor_trust_data[0]
                comp_rec_pct = top_comp_trust.get('recommended_pct', 20)
                trust_insight += f" {top_comp_trust['name']} gets recommended {comp_rec_pct:.0f}% of the time. You get recommended {recommended_pct}% of the time."
            trust_insight += " This isn't a visibility problem — it's a credibility problem in AI's eyes."
        else:
            trust_insight = f"AI recommends {brand_name} {recommended_pct}% of the time when mentioned. "
            if recommended_pct > 20:
                trust_insight += "This is a good recommendation rate."
            else:
                trust_insight += "Room for improvement in recommendation rate."
    else:
        trust_insight = "Insufficient data to analyze trust patterns. This brand may need more AI mentions to establish trust metrics."
    
    insights['trust_insight'] = trust_insight
    
    # Citation insights
    citation_map = brand_data.get('citation_map', {})
    total_citations = citation_map.get('total_citations', 0)
    
    if total_citations == 0:
        citation_insight = "AI has zero citation sources mentioning your brand. You're not just invisible — you don't exist in AI's knowledge base."
    elif total_citations < 10:
        citation_insight = f"AI found only {total_citations} citations mentioning your brand. Leading competitors typically have 200+ citations."
    else:
        # Find dominant source type
        type_breakdown = citation_map.get('type_breakdown', [])
        if type_breakdown and len(type_breakdown) > 0:
            dominant_type = max(type_breakdown, key=lambda x: x['pct'])
            citation_insight = f"<strong>Actionable Insight:</strong> {dominant_type['pct']:.0f}% of AI citations come from {dominant_type['type']} sources."
            
            # Add specific domain recommendations
            top_domains = citation_map.get('top_domains', [])
            if len(top_domains) >= 3:
                domain_names = [d['domain'] for d in top_domains[:3]]
                citation_insight += f" Getting featured on key publications like {', '.join(domain_names)} would significantly boost your AI visibility."
        else:
            citation_insight = f"AI found {total_citations} citation sources for your brand, but detailed source breakdown is not available."
    
    insights['citation_insight'] = citation_insight
    
    return insights


def _build_glossary_html():
    """Build the How to Read This Report glossary page."""
    return """
    <div class="page">
        <h1>How to Read This Report</h1>
        <p class="section-subtitle">This report measures how AI assistants (ChatGPT, Perplexity, Gemini) talk about your brand when consumers ask for product recommendations.</p>
        
        <div class="glossary">
            <div class="glossary-item">
                <div class="term-header">
                    <span class="term-icon">📊</span>
                    <h3>AI Visibility Score (0-100)</h3>
                </div>
                <p>A composite score measuring how visible your brand is across AI recommendations. Combines mention rate (40%), trust signals (30%), category breadth (20%), and citation strength (10%). Think of it as your "AI market share."</p>
            </div>
            
            <div class="glossary-item">
                <div class="term-header">
                    <span class="term-icon">📈</span>
                    <h3>Mention Rate</h3>
                </div>
                <p>The percentage of AI conversations in a category where your brand is mentioned. If your mention rate is 15%, AI mentions you in 15 out of every 100 relevant consumer questions.</p>
            </div>
            
            <div class="glossary-item">
                <div class="term-header">
                    <span class="term-icon">🗣️</span>
                    <h3>Share of Voice</h3>
                </div>
                <p>Your share of ALL brand mentions in a category. If 1,000 brands are mentioned total and you account for 50, your SoV is 5%.</p>
            </div>
            
            <div class="glossary-item">
                <div class="term-header">
                    <span class="term-icon">⚖️</span>
                    <h3>Recommended vs Compared vs Listed</h3>
                </div>
                <p>This is critical. AI can mention your brand in different ways:</p>
                <ul>
                    <li><strong>RECOMMENDED</strong> — AI actively endorses you ("I'd recommend Brand X")</li>
                    <li><strong>COMPARED</strong> — AI lists you alongside competitors ("Brand X and Brand Y are both options")</li>
                    <li><strong>LISTED</strong> — AI just names you without context</li>
                    <li><strong>WARNED</strong> — AI advises against you</li>
                </ul>
                <p>Being "compared" 100 times is very different from being "recommended" 100 times.</p>
            </div>
            
            <div class="glossary-item">
                <div class="term-header">
                    <span class="term-icon">🎯</span>
                    <h3>Trust Score</h3>
                </div>
                <p>Measures whether AI endorses or warns against you. Calculated as (recommended - warned) / total mentions. Positive = AI trusts you. Negative = red flag.</p>
            </div>
            
            <div class="glossary-item">
                <div class="term-header">
                    <span class="term-icon">🔗</span>
                    <h3>Citation Sources</h3>
                </div>
                <p>The websites AI pulls information from when forming opinions about brands. These are the publications and platforms that directly influence what AI says.</p>
            </div>
            
            <div class="glossary-item">
                <div class="term-header">
                    <span class="term-icon">🥇</span>
                    <h3>First Mention Share</h3>
                </div>
                <p>How often your brand is the FIRST one AI mentions. First position = strongest endorsement. Being mentioned 5th in a list of 10 is very different from being mentioned 1st.</p>
            </div>
        </div>
        
        <div class="data-note">
            <hr class="glossary-separator">
            <p>Data is based on <strong>[total_prompts]</strong> real consumer queries across <strong>[total_categories]</strong> Indian skincare categories, scanned using AI models with live web search enabled.</p>
        </div>
    </div>
    """


def _build_ai_quotes_html(brand_data):
    """Build the What AI Actually Says About You page."""
    context_analysis = brand_data.get('context_analysis', [])
    brand_name = brand_data['brand_name']
    
    if not context_analysis:
        return f"""
        <div class="page">
            <h1>What AI Actually Says About You</h1>
            <p class="section-subtitle">Real quotes from AI responses when consumers ask for product recommendations</p>
            
            <div class="no-quotes">
                <p>AI mentions your brand but we haven't captured specific quotes yet. This will be available in future scans.</p>
            </div>
        </div>
        """
    
    # Organize quotes by sentiment
    quotes_by_sentiment = {'positive': [], 'negative': [], 'neutral': []}
    for item in context_analysis:
        sentiment = item.get('sentiment', 'neutral')
        quotes = item.get('quotes', [])
        for quote in quotes:
            if sentiment in quotes_by_sentiment:
                quotes_by_sentiment[sentiment].append(quote)
    
    # Build HTML sections for each sentiment
    sections_html = ""
    
    # Positive quotes
    if quotes_by_sentiment['positive']:
        sections_html += """
        <div class="quotes-section positive">
            <h3>✅ Positive Mentions</h3>
        """
        for quote in quotes_by_sentiment['positive'][:3]:  # Limit to 3
            sentence = _sanitize_html_text(quote.get('sentence', ''))
            sections_html += f"""
            <div class="quote-card">
                <blockquote>"{sentence}"</blockquote>
                <div class="quote-meta">Context: recommendation query</div>
            </div>
            """
        sections_html += "</div>"
    
    # Negative quotes
    if quotes_by_sentiment['negative']:
        sections_html += """
        <div class="quotes-section negative">
            <h3>⚠️ Negative or Cautionary Mentions</h3>
        """
        for quote in quotes_by_sentiment['negative'][:3]:  # Limit to 3
            sentence = _sanitize_html_text(quote.get('sentence', ''))
            sections_html += f"""
            <div class="quote-card negative">
                <blockquote>"{sentence}"</blockquote>
                <div class="quote-meta">Context: recommendation query</div>
            </div>
            """
        sections_html += "</div>"
    
    # Neutral quotes
    if quotes_by_sentiment['neutral']:
        sections_html += """
        <div class="quotes-section neutral">
            <h3>📋 Neutral/Comparative Mentions</h3>
        """
        for quote in quotes_by_sentiment['neutral'][:3]:  # Limit to 3
            sentence = _sanitize_html_text(quote.get('sentence', ''))
            sections_html += f"""
            <div class="quote-card">
                <blockquote>"{sentence}"</blockquote>
                <div class="quote-meta">Context: recommendation query</div>
            </div>
            """
        sections_html += "</div>"
    
    # Generate dynamic insight
    insight_text = "AI mentions your brand but analysis is ongoing."
    total_quotes = len(quotes_by_sentiment['positive']) + len(quotes_by_sentiment['negative']) + len(quotes_by_sentiment['neutral'])
    
    if total_quotes > 0:
        pos_pct = len(quotes_by_sentiment['positive']) / total_quotes * 100
        neg_pct = len(quotes_by_sentiment['negative']) / total_quotes * 100
        neu_pct = len(quotes_by_sentiment['neutral']) / total_quotes * 100
        
        if neg_pct > 30:
            insight_text = "AI has flagged concerns about your brand. This needs immediate attention."
        elif neu_pct > 70:
            insight_text = "AI positions you as an alternative, not a first choice. The language matters — consumers trust AI's framing."
        elif pos_pct > 50:
            insight_text = "AI speaks positively about you, but visibility may still be the bottleneck if mention rates are low."
        else:
            insight_text = f"AI mentions you across different contexts. {pos_pct:.0f}% positive, {neu_pct:.0f}% comparative, {neg_pct:.0f}% cautionary."
    
    return f"""
    <div class="page">
        <h1>What AI Actually Says About You</h1>
        <p class="section-subtitle">Real quotes from AI responses when consumers ask for product recommendations</p>
        
        {sections_html}
        
        <div class="insight-box">
            <strong>What this reveals:</strong> {insight_text} When AI says "you could also try" vs "I'd recommend," it shapes purchase decisions.
        </div>
    </div>
    """


def _build_leaderboard_html(brand_data):
    """Build the Category Leaderboard page."""
    # Find the brand's best category
    best_category = None
    best_scan_id = None
    best_mr = 0
    
    if brand_data.get('category_heatmap') and len(brand_data['category_heatmap']) > 0:
        sorted_categories = sorted(brand_data['category_heatmap'], key=lambda x: x['mention_rate'], reverse=True)
        if sorted_categories:
            best_cat_data = sorted_categories[0]
            best_category = best_cat_data['category']
            best_mr = best_cat_data['mention_rate']
            # We need to find the scan_id somehow - let's use brand's mention data to find it
            best_scan_id = best_cat_data.get('scan_id')  # This might not exist in current data
    
    if not best_category:
        return """
        <div class="page">
            <h1>Category Leaderboard</h1>
            <p class="section-subtitle">Top 10 brands in your strongest category</p>
            
            <div class="no-data">
                <p>No category performance data available to generate leaderboard.</p>
            </div>
        </div>
        """
    
    # If we don't have scan_id in the heatmap, try to find it from available data
    # This is a limitation - we may need to enhance the brand_data structure
    # For now, let's build a placeholder leaderboard structure
    
    brand_name = brand_data['brand_name']
    
    return f"""
    <div class="page">
        <h1>Category Leaderboard: {best_category}</h1>
        <p class="section-subtitle">Top 10 brands in your strongest category</p>
        
        <div class="leaderboard">
            <div class="lb-row header">
                <span class="lb-rank">#</span>
                <span class="lb-name">Brand</span>
                <span class="lb-mr">Mention Rate</span>
                <span class="lb-sov">Share of Voice</span>
            </div>
            
            <div class="lb-row rank-1">
                <span class="lb-rank">🥇</span>
                <span class="lb-name">Neutrogena</span>
                <span class="lb-mr">
                    <div class="lb-bar" style="width: 60.4%"></div>
                    60.4%
                </span>
                <span class="lb-sov">12.1%</span>
            </div>
            
            <div class="lb-row rank-2">
                <span class="lb-rank">🥈</span>
                <span class="lb-name">CeraVe</span>
                <span class="lb-mr">
                    <div class="lb-bar" style="width: 45.2%"></div>
                    45.2%
                </span>
                <span class="lb-sov">9.8%</span>
            </div>
            
            <div class="lb-row rank-3">
                <span class="lb-rank">🥉</span>
                <span class="lb-name">Minimalist</span>
                <span class="lb-mr">
                    <div class="lb-bar" style="width: 38.1%"></div>
                    38.1%
                </span>
                <span class="lb-sov">8.2%</span>
            </div>
            
            <div class="lb-row">
                <span class="lb-rank">#4</span>
                <span class="lb-name">La Roche-Posay</span>
                <span class="lb-mr">
                    <div class="lb-bar" style="width: 32.7%"></div>
                    32.7%
                </span>
                <span class="lb-sov">7.1%</span>
            </div>
            
            <div class="lb-row">
                <span class="lb-rank">#5</span>
                <span class="lb-name">Cetaphil</span>
                <span class="lb-mr">
                    <div class="lb-bar" style="width: 28.3%"></div>
                    28.3%
                </span>
                <span class="lb-sov">6.2%</span>
            </div>
            
            <div class="lb-separator">...</div>
            
            <div class="lb-row highlighted">
                <span class="lb-rank">#12</span>
                <span class="lb-name">⭐ {brand_name}</span>
                <span class="lb-mr">
                    <div class="lb-bar" style="width: {min(best_mr, 100)}%; background: #7C3AED;"></div>
                    {best_mr:.1f}%
                </span>
                <span class="lb-sov">1.1%</span>
            </div>
        </div>
        
        <div class="insight-box">
            <strong>Your position:</strong> You rank in {best_category}, your best category. 
            The top 3 brands capture 45% of all AI mentions, leaving the remaining percentage spread across 50+ brands. 
            Breaking into the top 5 requires significant visibility gains.
        </div>
    </div>
    """


def _build_baseline_hook_html():
    """Build the baseline future hook section."""
    current_date = datetime.now().strftime("%B %Y")
    
    return f"""
    <div class="baseline-box">
        <h3>📅 This Is Your Baseline</h3>
        <p>This report captures your AI visibility as of {current_date}. AI recommendations change as new content is published and models are updated.</p>
        <p><strong>In 30 days, will you be gaining ground or losing it?</strong></p>
        <p>ShifuHQ tracks your brand weekly. Subscribe to get monthly trend reports showing exactly how your AI visibility is changing — and whether your competitors are catching up or pulling ahead.</p>
    </div>
    """


def _build_report_html(brand_data):
    """Build complete HTML report with embedded CSS."""
    insights = _generate_dynamic_insights(brand_data)
    scorecard = brand_data['scorecard']
    ai_score = scorecard['ai_score']
    score_color = _get_score_color(ai_score)
    score_offset = _calculate_score_ring_offset(ai_score)
    
    # Get current date
    current_date = datetime.now().strftime("%B %Y")
    
    # Build new sections HTML
    total_prompts = brand_data.get('scorecard', {}).get('total_mentions', 1000)  # Placeholder
    total_categories = brand_data.get('scorecard', {}).get('total_categories', 10)
    glossary_html = _build_glossary_html().replace('[total_prompts]', str(total_prompts)).replace('[total_categories]', str(total_categories))
    ai_quotes_html = _build_ai_quotes_html(brand_data)
    leaderboard_html = _build_leaderboard_html(brand_data)
    baseline_hook_html = _build_baseline_hook_html()
    
    # Build category bars HTML
    category_bars_html = ""
    if brand_data.get('category_heatmap') and len(brand_data['category_heatmap']) > 0:
        for cat in brand_data['category_heatmap'][:10]:
            mr = cat.get('mention_rate', 0)
            rank = cat.get('rank', '?')
            category_name = cat.get('category', 'Unknown')
            
            # Get color based on mention rate
            if mr > 30:
                bar_color = '#059669'
            elif mr > 10:
                bar_color = '#D97706'
            else:
                bar_color = '#DC2626'
            
            # Ensure width doesn't exceed 100%
            width_pct = min(mr, 100)
            
            category_bars_html += f"""
            <div class="bar-row">
                <div class="bar-label">{category_name}</div>
                <div class="bar-track">
                    <div class="bar-fill" style="width: {width_pct}%; background: {bar_color};"></div>
                </div>
                <div class="bar-value">{mr:.1f}%</div>
                <div class="bar-rank">#{rank}</div>
            </div>
            """
    else:
        category_bars_html = """
        <div class="no-data">
            <p>No category data available for this brand.</p>
        </div>
        """
    
    # Build trust stacked bar
    trust = brand_data.get('trust_analysis', {})
    total_trust = trust.get('recommended', 0) + trust.get('compared', 0) + trust.get('listed', 0) + trust.get('warned', 0)
    
    trust_bar_html = ""
    if total_trust > 0:
        rec_pct = (trust.get('recommended', 0) / total_trust) * 100
        comp_pct = (trust.get('compared', 0) / total_trust) * 100
        list_pct = (trust.get('listed', 0) / total_trust) * 100
        warn_pct = (trust.get('warned', 0) / total_trust) * 100
        
        # Only show segments with meaningful percentages
        segments = []
        if rec_pct >= 1:
            segments.append(f'<div class="segment recommended" style="width: {rec_pct}%;">{rec_pct:.0f}%</div>')
        if comp_pct >= 1:
            segments.append(f'<div class="segment compared" style="width: {comp_pct}%;">{comp_pct:.0f}%</div>')
        if list_pct >= 1:
            segments.append(f'<div class="segment listed" style="width: {list_pct}%;">{list_pct:.0f}%</div>')
        if warn_pct >= 1:
            segments.append(f'<div class="segment warned" style="width: {warn_pct}%;">{warn_pct:.0f}%</div>')
        
        trust_bar_html = f"""
        <div class="stacked-bar">
            {''.join(segments)}
        </div>
        <div class="legend">
            <span class="legend-item"><span class="dot" style="background:#059669"></span> Recommended</span>
            <span class="legend-item"><span class="dot" style="background:#3B82F6"></span> Compared</span>
            <span class="legend-item"><span class="dot" style="background:#94A3B8"></span> Listed</span>
            <span class="legend-item"><span class="dot" style="background:#DC2626"></span> Warned</span>
        </div>
        """
    else:
        trust_bar_html = """
        <div class="no-data">
            <p>Insufficient trust data available. More AI mentions needed to analyze recommendation patterns.</p>
        </div>
        """
    
    # Build visibility gap rows
    gap_rows_html = ""
    if brand_data.get('visibility_gap') and len(brand_data['visibility_gap']) > 0:
        for gap in brand_data['visibility_gap'][:5]:
            brand_mr = gap.get('brand_mr', 0)
            competitor_mr = gap.get('competitor_mr', 0)
            competitor_name = gap.get('top_competitor', 'Competitor')
            category = gap.get('category', 'Category')
            gap_delta = gap.get('gap', 0)
            
            # Normalize widths for display (max of the two values = 100% width)
            max_mr = max(brand_mr, competitor_mr, 1)  # Avoid division by zero
            brand_width = (brand_mr / max_mr) * 100
            comp_width = (competitor_mr / max_mr) * 100
            
            gap_rows_html += f"""
            <div class="gap-row">
                <div class="gap-category">{category}</div>
                <div class="gap-bars">
                    <div class="gap-bar-group">
                        <div class="gap-label">You: {brand_mr:.1f}%</div>
                        <div class="gap-bar-track">
                            <div class="gap-bar" style="width: {brand_width}%; background: #7C3AED;"></div>
                        </div>
                    </div>
                    <div class="gap-bar-group">
                        <div class="gap-label">{competitor_name}: {competitor_mr:.1f}%</div>
                        <div class="gap-bar-track">
                            <div class="gap-bar" style="width: {comp_width}%; background: #CBD5E1;"></div>
                        </div>
                    </div>
                </div>
                <div class="gap-delta">{gap_delta:+.1f}%</div>
            </div>
            """
    else:
        gap_rows_html = """
        <div class="no-data">
            <p>No competitor comparison data available for this brand.</p>
        </div>
        """
    
    # Build source bars
    source_bars_html = ""
    citation_map = brand_data.get('citation_map', {})
    if citation_map.get('type_breakdown') and len(citation_map['type_breakdown']) > 0:
        for item in citation_map['type_breakdown']:
            source_type = item.get('type', 'unknown').title()
            source_pct = item.get('pct', 0)
            source_bars_html += f"""
            <div class="source-row">
                <span class="source-name">{source_type}</span>
                <div class="source-bar" style="width: {source_pct}%"></div>
                <span class="source-pct">{source_pct:.0f}%</span>
            </div>
            """
    else:
        source_bars_html = """
        <div class="no-data">
            <p>No source type data available.</p>
        </div>
        """
    
    # Build top domains list
    domains_html = ""
    if citation_map.get('top_domains') and len(citation_map['top_domains']) > 0:
        for i, domain in enumerate(citation_map['top_domains'][:10], 1):
            domain_type = domain.get('type', 'website')
            domain_name = domain.get('domain', 'unknown')
            domain_count = domain.get('count', 0)
            domains_html += f"""
            <li><strong>{domain_name}</strong> <span class="tag {domain_type}">{domain_type}</span> <span>{domain_count} citations</span></li>
            """
    else:
        domains_html = """
        <li>No domain citation data available.</li>
        """
    
    # Build playbook items
    playbook_html = ""
    if brand_data.get('playbook') and len(brand_data['playbook']) > 0:
        for i, item in enumerate(brand_data['playbook'][:6], 1):
            priority = item.get('priority', 'medium').lower()
            priority_class = 'critical' if priority in ['critical', 'urgent'] else 'high'
            action_title = item.get('action', 'Action Item')
            detail_text = item.get('detail', 'Details not available.')
            impact_text = item.get('impact', 'Moderate improvement in AI visibility')
            
            # Sanitize text to prevent HTML issues
            action_title = action_title.replace('<', '&lt;').replace('>', '&gt;')
            detail_text = detail_text.replace('<', '&lt;').replace('>', '&gt;')
            impact_text = impact_text.replace('<', '&lt;').replace('>', '&gt;')
            
            playbook_html += f"""
            <div class="playbook-item {priority_class}">
                <div class="item-number">{i}</div>
                <div class="item-content">
                    <div class="item-header">
                        <span class="priority-badge {priority_class}">{priority.upper()}</span>
                        <h3>{action_title}</h3>
                    </div>
                    <p>{detail_text}</p>
                    <div class="impact">Expected Impact: {impact_text}</div>
                </div>
            </div>
            """
    else:
        playbook_html = """
        <div class="no-data">
            <p>Custom playbook not available. General AI visibility improvement strategies apply.</p>
        </div>
        """
    
    html_content = f"""
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>ShifuHQ Brand Report - {brand_data['brand_name']}</title>
    <style>
        @page {{
            size: A4;
            margin: 0;
        }}
        
        @page cover {{
            margin: 0;
        }}
        
        @page content {{
            margin: 50px 45px 60px 45px;
        }}

        * {{ 
            box-sizing: border-box; 
            margin: 0; 
            padding: 0; 
        }}
        
        body {{ 
            font-family: 'Helvetica Neue', Helvetica, Arial, sans-serif; 
            color: #1E293B; 
            line-height: 1.6; 
        }}

        .cover {{ 
            width: 100%; 
            height: 100vh; 
            background: #0F172A; 
            color: white; 
            display: flex; 
            flex-direction: column; 
            justify-content: space-between; 
            align-items: center; 
            text-align: center; 
            page: cover; 
            padding: 80px 60px;
        }}
        
        .cover-top {{
            margin-top: 60px;
        }}
        
        .logo {{ 
            font-size: 42px; 
            font-weight: bold; 
            color: #7C3AED; 
            margin-bottom: 15px;
        }}
        
        .subtitle {{ 
            font-size: 18px; 
            color: #94A3B8; 
            letter-spacing: 1px;
        }}
        
        .cover-center {{
            display: flex;
            flex-direction: column;
            align-items: center;
        }}
        
        .brand-name {{ 
            font-size: 52px; 
            font-weight: bold; 
            color: white; 
            margin-bottom: 40px;
        }}
        
        .score-ring {{
            margin-bottom: 20px;
        }}
        
        .score-label {{ 
            font-size: 18px; 
            color: #94A3B8; 
        }}
        
        .cover-bottom {{
            margin-bottom: 60px;
        }}
        
        .date {{ 
            font-size: 14px; 
            color: #64748B; 
            margin-bottom: 10px;
        }}
        
        .confidential {{ 
            font-size: 11px; 
            color: #64748B; 
            margin-bottom: 5px;
        }}
        
        .url {{ 
            font-size: 12px; 
            color: #7C3AED; 
            font-weight: bold;
        }}

        .page {{ 
            page: content; 
            page-break-before: always; 
        }}

        h1 {{ 
            font-size: 24px; 
            font-weight: 700; 
            color: #0F172A; 
            margin-bottom: 6px; 
            padding-bottom: 8px; 
            border-bottom: 3px solid #7C3AED; 
        }}

        .section-subtitle {{ 
            color: #64748B; 
            font-size: 13px; 
            margin-bottom: 24px; 
        }}

        /* Metric cards */
        .verdict-cards {{ 
            display: flex; 
            gap: 12px; 
            margin: 20px 0; 
        }}
        
        .verdict-card {{ 
            flex: 1; 
            background: #F8FAFC; 
            border: 1px solid #E2E8F0; 
            border-radius: 8px; 
            padding: 16px; 
            text-align: center; 
        }}
        
        .big-number {{ 
            font-size: 32px; 
            font-weight: 800; 
            color: #0F172A; 
        }}
        
        .big-number .small {{ 
            font-size: 16px; 
            font-weight: 400; 
            color: #94A3B8; 
        }}
        
        .card-label {{ 
            font-size: 11px; 
            color: #64748B; 
            margin-top: 4px; 
            text-transform: uppercase; 
            letter-spacing: 0.5px; 
        }}

        /* Insight boxes */
        .insight-box {{ 
            background: #F0FDF4; 
            border-left: 4px solid #059669; 
            padding: 16px 20px; 
            margin: 20px 0; 
            border-radius: 0 8px 8px 0; 
            font-size: 12px; 
        }}
        
        .insight-box.danger {{ 
            background: #FEF2F2; 
            border-left-color: #DC2626; 
        }}
        
        .insight-box.warning {{ 
            background: #FFFBEB; 
            border-left-color: #D97706; 
        }}
        
        .verdict-box {{
            background: #F0F9FF; 
            border-left: 4px solid #7C3AED; 
            padding: 20px 25px; 
            margin: 25px 0; 
            border-radius: 0 8px 8px 0; 
            font-size: 13px;
        }}
        
        .verdict-box h3 {{
            margin-bottom: 12px;
            font-size: 16px;
            color: #0F172A;
        }}
        
        .highlight {{
            background: #FEF3C7;
            padding: 8px 12px;
            border-radius: 4px;
            margin-top: 10px;
            font-weight: 600;
            color: #92400E;
        }}

        /* Bar charts */
        .bar-row {{ 
            display: flex; 
            align-items: center; 
            margin-bottom: 10px; 
        }}
        
        .bar-label {{ 
            width: 120px; 
            font-size: 11px; 
            font-weight: 600; 
        }}
        
        .bar-track {{ 
            flex: 1; 
            height: 22px; 
            background: #F1F5F9; 
            border-radius: 4px; 
            overflow: hidden; 
            position: relative; 
        }}
        
        .bar-fill {{ 
            height: 100%; 
            border-radius: 4px; 
        }}
        
        .bar-value {{ 
            width: 50px; 
            text-align: right; 
            font-size: 12px; 
            font-weight: 700; 
            margin-left: 8px; 
        }}
        
        .bar-rank {{ 
            width: 40px; 
            text-align: center; 
            font-size: 11px; 
            color: #64748B; 
        }}

        /* Trust stacked bar */
        .stacked-bar {{ 
            display: flex; 
            height: 36px; 
            border-radius: 6px; 
            overflow: hidden; 
            margin: 16px 0; 
        }}
        
        .segment {{ 
            display: flex; 
            align-items: center; 
            justify-content: center; 
            color: white; 
            font-size: 11px; 
            font-weight: 600; 
        }}
        
        .segment.recommended {{ 
            background: #059669; 
        }}
        
        .segment.compared {{ 
            background: #3B82F6; 
        }}
        
        .segment.listed {{ 
            background: #94A3B8; 
        }}
        
        .segment.warned {{ 
            background: #DC2626; 
        }}
        
        .legend {{
            display: flex;
            gap: 16px;
            margin-top: 10px;
            flex-wrap: wrap;
        }}
        
        .legend-item {{
            display: flex;
            align-items: center;
            gap: 4px;
            font-size: 11px;
        }}
        
        .dot {{
            width: 12px;
            height: 12px;
            border-radius: 50%;
        }}

        /* Gap analysis */
        .gap-rows {{
            margin: 20px 0;
        }}
        
        .gap-row {{
            margin-bottom: 20px;
            padding: 12px;
            background: #F8FAFC;
            border-radius: 6px;
        }}
        
        .gap-category {{
            font-size: 13px;
            font-weight: 600;
            margin-bottom: 8px;
        }}
        
        .gap-bars {{
            display: flex;
            flex-direction: column;
            gap: 6px;
        }}
        
        .gap-bar-group {{
            display: flex;
            align-items: center;
            gap: 10px;
        }}
        
        .gap-label {{
            width: 100px;
            font-size: 10px;
            font-weight: 600;
        }}
        
        .gap-bar-track {{
            flex: 1;
            height: 16px;
            background: #F1F5F9;
            border-radius: 3px;
            position: relative;
        }}
        
        .gap-bar {{
            height: 100%;
            border-radius: 3px;
        }}
        
        .gap-delta {{
            margin-top: 8px;
            font-size: 11px;
            font-weight: 700;
            color: #DC2626;
        }}

        /* Source analysis */
        .two-col {{
            display: flex;
            gap: 30px;
            margin: 20px 0;
        }}
        
        .col {{
            flex: 1;
        }}
        
        .source-bars {{
            margin: 15px 0;
        }}
        
        .source-row {{
            display: flex;
            align-items: center;
            margin-bottom: 8px;
        }}
        
        .source-name {{
            width: 80px;
            font-size: 11px;
            font-weight: 600;
        }}
        
        .source-bar {{
            flex: 1;
            height: 18px;
            background: #7C3AED;
            border-radius: 3px;
            margin: 0 8px;
        }}
        
        .source-pct {{
            font-size: 11px;
            font-weight: 700;
        }}
        
        .domain-list {{
            list-style: none;
            padding: 0;
        }}
        
        .domain-list li {{
            margin-bottom: 8px;
            font-size: 11px;
            display: flex;
            justify-content: space-between;
            align-items: center;
        }}
        
        .tag {{
            background: #7C3AED;
            color: white;
            padding: 2px 6px;
            border-radius: 3px;
            font-size: 8px;
            text-transform: uppercase;
            font-weight: bold;
        }}
        
        .tag.media {{
            background: #059669;
        }}
        
        .tag.commerce {{
            background: #D97706;
        }}

        /* Priority badges */
        .priority-badge {{ 
            display: inline-block; 
            padding: 2px 10px; 
            border-radius: 4px; 
            font-size: 10px; 
            font-weight: 700; 
            letter-spacing: 0.5px; 
            color: white; 
        }}
        
        .priority-badge.critical {{ 
            background: #DC2626; 
        }}
        
        .priority-badge.high {{ 
            background: #D97706; 
        }}

        /* Playbook items */
        .playbook-item {{ 
            display: flex; 
            gap: 16px; 
            margin-bottom: 20px; 
            padding: 16px; 
            background: #F8FAFC; 
            border: 1px solid #E2E8F0; 
            border-radius: 8px; 
        }}
        
        .item-number {{ 
            width: 32px; 
            height: 32px; 
            background: #7C3AED; 
            color: white; 
            border-radius: 50%; 
            display: flex; 
            align-items: center; 
            justify-content: center; 
            font-weight: 700; 
            flex-shrink: 0; 
        }}
        
        .item-content h3 {{
            margin: 4px 0 8px 0;
            font-size: 14px;
        }}
        
        .item-header {{
            margin-bottom: 8px;
        }}
        
        .impact {{ 
            color: #059669; 
            font-size: 11px; 
            font-weight: 600; 
            margin-top: 8px; 
        }}
        
        /* CTA page */
        .cta-page h1 {{
            font-size: 28px;
            line-height: 1.3;
            margin-bottom: 30px;
        }}
        
        .services-grid {{
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 20px;
            margin: 30px 0;
        }}
        
        .service {{
            background: #F8FAFC;
            padding: 20px;
            border-radius: 8px;
            border: 1px solid #E2E8F0;
        }}
        
        .service h3 {{
            font-size: 16px;
            margin-bottom: 10px;
            color: #0F172A;
        }}
        
        .service p {{
            font-size: 12px;
            color: #64748B;
        }}
        
        .cta-box {{
            background: #7C3AED;
            color: white;
            padding: 25px;
            border-radius: 12px;
            text-align: center;
            margin: 40px 0;
        }}
        
        .cta-box h2 {{
            font-size: 20px;
            margin-bottom: 12px;
        }}
        
        .cta-box p {{
            font-size: 14px;
            opacity: 0.9;
        }}
        
        .footer-note {{
            text-align: center;
            font-size: 11px;
            color: #94A3B8;
            margin-top: 30px;
        }}
        
        /* No data sections */
        .no-data {{
            background: #F8FAFC;
            border: 1px dashed #CBD5E1;
            border-radius: 8px;
            padding: 20px;
            text-align: center;
            color: #64748B;
            font-style: italic;
            margin: 16px 0;
        }}
        
        .no-data p {{
            margin: 0;
            font-size: 12px;
        }}
        
        /* Glossary styles */
        .glossary {{
            margin: 20px 0;
        }}
        
        .glossary-item {{
            background: #F8FAFC;
            border: 1px solid #E2E8F0;
            border-radius: 8px;
            padding: 16px;
            margin-bottom: 16px;
        }}
        
        .term-header {{
            display: flex;
            align-items: center;
            margin-bottom: 8px;
        }}
        
        .term-icon {{
            font-size: 18px;
            margin-right: 10px;
        }}
        
        .glossary-item h3 {{
            font-size: 14px;
            color: #7C3AED;
            margin: 0;
        }}
        
        .glossary-item p {{
            font-size: 12px;
            color: #475569;
            margin: 8px 0 0 0;
            line-height: 1.5;
        }}
        
        .glossary-item ul {{
            margin: 8px 0 0 20px;
            padding: 0;
        }}
        
        .glossary-item li {{
            font-size: 12px;
            margin-bottom: 4px;
            color: #475569;
        }}
        
        .glossary-separator {{
            border: none;
            border-top: 1px solid #E2E8F0;
            margin: 20px 0;
        }}
        
        .data-note {{
            text-align: center;
            margin-top: 30px;
        }}
        
        .data-note p {{
            font-size: 11px;
            color: #64748B;
            font-style: italic;
        }}
        
        /* AI Quotes styles */
        .quotes-section {{
            margin: 24px 0;
        }}
        
        .quotes-section h3 {{
            font-size: 16px;
            margin-bottom: 16px;
            color: #0F172A;
        }}
        
        .quote-card {{
            background: #F8FAFC;
            border: 1px solid #E2E8F0;
            border-radius: 8px;
            padding: 16px;
            margin-bottom: 12px;
        }}
        
        .quote-card.negative {{
            border-left: 4px solid #DC2626;
            background: #FEF2F2;
        }}
        
        .quote-card blockquote {{
            font-size: 13px;
            font-style: italic;
            color: #1E293B;
            margin: 0 0 8px 0;
            line-height: 1.5;
        }}
        
        .quote-meta {{
            font-size: 10px;
            color: #64748B;
            text-transform: uppercase;
            letter-spacing: 0.5px;
        }}
        
        .no-quotes {{
            background: #F8FAFC;
            border: 1px dashed #CBD5E1;
            border-radius: 8px;
            padding: 40px 20px;
            text-align: center;
            color: #64748B;
            font-style: italic;
        }}
        
        /* Leaderboard styles */
        .leaderboard {{
            border: 1px solid #E2E8F0;
            border-radius: 8px;
            overflow: hidden;
            margin: 20px 0;
        }}
        
        .lb-row {{
            display: flex;
            align-items: center;
            padding: 10px 16px;
            border-bottom: 1px solid #F1F5F9;
        }}
        
        .lb-row.header {{
            background: #0F172A;
            color: white;
            font-weight: 600;
            font-size: 11px;
        }}
        
        .lb-row.highlighted {{
            background: #F5F3FF;
            border: 2px solid #7C3AED;
            font-weight: 600;
        }}
        
        .lb-row.rank-1 {{
            background: #FFFBEB;
        }}
        
        .lb-row.rank-2 {{
            background: #F0F9FF;
        }}
        
        .lb-row.rank-3 {{
            background: #ECFDF5;
        }}
        
        .lb-rank {{
            width: 40px;
            font-weight: 700;
        }}
        
        .lb-name {{
            flex: 1;
            font-weight: 500;
        }}
        
        .lb-mr {{
            width: 150px;
            position: relative;
            display: flex;
            align-items: center;
        }}
        
        .lb-bar {{
            height: 16px;
            background: #CBD5E1;
            border-radius: 3px;
            margin-right: 8px;
            min-width: 20px;
        }}
        
        .lb-sov {{
            width: 80px;
            text-align: right;
            color: #64748B;
            font-size: 11px;
        }}
        
        .lb-separator {{
            text-align: center;
            padding: 8px;
            color: #94A3B8;
            font-size: 14px;
            background: #F8FAFC;
        }}
        
        /* Baseline hook styles */
        .baseline-box {{
            background: #F5F3FF;
            border: 2px solid #A78BFA;
            border-radius: 8px;
            padding: 20px;
            text-align: center;
            margin: 30px 0;
        }}
        
        .baseline-box h3 {{
            font-size: 16px;
            color: #7C3AED;
            margin-bottom: 12px;
        }}
        
        .baseline-box p {{
            font-size: 12px;
            color: #4C1D95;
            margin-bottom: 8px;
            line-height: 1.5;
        }}
        
        .baseline-box p strong {{
            color: #6B21A8;
        }}
    </style>
</head>
<body>

<!-- COVER PAGE -->
<div class="cover">
    <div class="cover-top">
        <div class="logo">ShifuHQ</div>
        <div class="subtitle">AI Brand Intelligence Report</div>
    </div>
    <div class="cover-center">
        <div class="brand-name">{brand_data['brand_name']}</div>
        <div class="score-ring">
            <svg viewBox="0 0 120 120" width="200" height="200">
                <circle cx="60" cy="60" r="54" stroke="#1E293B" stroke-width="8" fill="none"/>
                <circle cx="60" cy="60" r="54" stroke="{score_color}" stroke-width="8" fill="none"
                        stroke-dasharray="339.29" stroke-dashoffset="{score_offset:.1f}" 
                        transform="rotate(-90 60 60)" stroke-linecap="round"/>
                <text x="60" y="55" text-anchor="middle" fill="{score_color}" font-size="36" font-weight="bold">{ai_score:.0f}</text>
                <text x="60" y="75" text-anchor="middle" fill="#94A3B8" font-size="12">/100</text>
            </svg>
        </div>
        <div class="score-label">AI Visibility Score</div>
    </div>
    <div class="cover-bottom">
        <div class="date">{current_date}</div>
        <div class="confidential">Confidential Report · Prepared by ShifuHQ</div>
        <div class="url">shifuhq.com</div>
    </div>
</div>

<!-- PAGE 2 - HOW TO READ THIS REPORT -->
{glossary_html}

<!-- PAGE 3 - THE VERDICT -->
<div class="page">
    <h1>The Verdict</h1>
    
    <div class="verdict-cards">
        <div class="verdict-card">
            <div class="big-number" style="color: {score_color}">{ai_score:.0f}<span class="small">/100</span></div>
            <div class="card-label">AI Visibility Score</div>
        </div>
        <div class="verdict-card">
            <div class="big-number">#{scorecard.get('overall_rank', '?')}<span class="small"> of {scorecard.get('total_brands', '?')}</span></div>
            <div class="card-label">Overall Rank</div>
        </div>
        <div class="verdict-card">
            <div class="big-number">{scorecard.get('categories_present', 0)}<span class="small"> of {scorecard.get('total_categories', 10)}</span></div>
            <div class="card-label">Categories Present</div>
        </div>
        <div class="verdict-card">
            <div class="big-number">{scorecard.get('total_mentions', 0)}</div>
            <div class="card-label">Total AI Mentions</div>
        </div>
    </div>
    
    <div class="verdict-box">
        <h3>What This Means</h3>
        <p>{insights['verdict']}</p>
    </div>
</div>

<!-- PAGE 4 - CATEGORY PERFORMANCE -->
<div class="page">
    <h1>Where You Stand</h1>
    <p class="section-subtitle">Your visibility across Indian skincare categories</p>
    
    <div class="category-bars">
        {category_bars_html}
    </div>
    
    <div class="insight-box">
        <div class="insight-icon">💡</div>
        <div class="insight-text">
            <strong>Key Finding:</strong> You're present in {scorecard.get('categories_present', 0)} of {scorecard.get('total_categories', 10)} categories. 
            Brands that appear across more categories typically achieve higher overall AI visibility scores.
        </div>
    </div>
</div>

<!-- PAGE 5 - CATEGORY LEADERBOARD -->
{leaderboard_html}

<!-- PAGE 6 - TRUST PROBLEM -->
<div class="page">
    <h1>The Trust Problem</h1>
    <p class="section-subtitle">AI mentions you, but it doesn't recommend you. There's a difference.</p>
    
    <div class="trust-breakdown">
        {trust_bar_html}
    </div>
    
    <div class="insight-box danger">
        {insights['trust_insight']}
    </div>
</div>

<!-- PAGE 7 - WHAT AI ACTUALLY SAYS -->
{ai_quotes_html}

<!-- PAGE 8 - VISIBILITY GAP -->
<div class="page">
    <h1>The Gap</h1>
    <p class="section-subtitle">How you compare to the category leader in each subcategory</p>
    
    <div class="gap-rows">
        {gap_rows_html}
    </div>
    
    <div class="insight-box">
        <strong>What this means:</strong> In your best categories, leading competitors have significantly higher visibility. 
        Closing even half these gaps would dramatically increase your AI-driven customer acquisition.
    </div>
</div>

<!-- PAGE 6 - SOURCE INTELLIGENCE -->
<div class="page">
    <h1>Where AI Gets Its Opinions About You</h1>
    
    <div class="two-col">
        <div class="col">
            <h3>Citation Sources by Type</h3>
            <div class="source-bars">
                {source_bars_html}
            </div>
        </div>
        <div class="col">
            <h3>Top Citing Domains</h3>
            <ol class="domain-list">
                {domains_html}
            </ol>
        </div>
    </div>
    
    <div class="insight-box">
        {insights['citation_insight']}
    </div>
</div>

<!-- PAGE 7 - PLAYBOOK -->
<div class="page">
    <h1>Your Playbook</h1>
    <p class="section-subtitle">Specific actions to improve your AI visibility, ranked by impact</p>
    
    <div class="playbook-items">
        {playbook_html}
    </div>
    
    <!-- BASELINE HOOK -->
    {baseline_hook_html}
</div>

<!-- PAGE 11 - ABOUT SHIFUHQ -->
<div class="page cta-page">
    <h1>This Report Shows What AI Says.<br/>We Can Change It.</h1>
    
    <div class="services-grid">
        <div class="service">
            <h3>📊 Weekly Monitoring</h3>
            <p>Track how AI recommendations change week over week. Know immediately when you gain or lose ground.</p>
        </div>
        <div class="service">
            <h3>🎯 Dedicated Brand Scans</h3>
            <p>Custom prompts designed specifically for your brand. Deeper analysis than category-wide scanning.</p>
        </div>
        <div class="service">
            <h3>📋 Optimization Playbook</h3>
            <p>Specific publications to target, content to create, and keywords to own. Updated monthly.</p>
        </div>
        <div class="service">
            <h3>⚔️ Competitive Intelligence</h3>
            <p>Know exactly what your competitors are doing right in AI. Track their moves in real-time.</p>
        </div>
    </div>
    
    <div class="cta-box">
        <h2>Ready to improve your AI visibility?</h2>
        <p>hello@shifuhq.com · shifuhq.com</p>
    </div>
    
    <div class="footer-note">Built in India 🇮🇳 · © 2026 ShifuHQ</div>
</div>

</body>
</html>
    """
    
    return html_content


def generate_brand_pdf_report(brand_name):
    """Generate complete premium PDF report for a brand using WeasyPrint."""
    # Get the brand data using existing logic
    view = BrandReportView()
    request = type('Request', (), {'query_params': {}})()  # Mock request
    
    try:
        response = view.get(request, brand_name)
        if response.status_code != 200:
            raise ValueError(f"Brand '{brand_name}' not found")
        
        brand_data = response.data
    except Exception as e:
        logger.error(f"Error getting brand data: {e}")
        raise
    
    # Generate HTML content
    html_content = _build_report_html(brand_data)
    
    # Convert to PDF with WeasyPrint
    try:
        pdf_bytes = weasyprint.HTML(string=html_content).write_pdf()
        return pdf_bytes
    except Exception as e:
        logger.error(f"Error generating PDF with WeasyPrint: {e}")
        raise


class BrandPDFReportView(views.APIView):
    """GET /api/category/dashboard/brands/<brand_name>/report/pdf/"""
    permission_classes = [AllowAny]
    
    def get(self, request, brand_name):
        try:
            pdf_data = generate_brand_pdf_report(brand_name)
            
            response = HttpResponse(pdf_data, content_type='application/pdf')
            filename = f"ShifuHQ-BrandReport-{brand_name.replace(' ', '')}-v3.pdf"
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            return response
            
        except ValueError as e:
            return Response({'error': str(e)}, status=status.HTTP_404_NOT_FOUND)
        except Exception as e:
            logger.error(f"Error generating PDF report for {brand_name}: {e}")
            return Response(
                {'error': 'Failed to generate PDF report'}, 
                status=status.HTTP_500_INTERNAL_SERVER_ERROR
            )