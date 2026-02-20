"""
Premium PDF Brand Intelligence Report Generator.
Generates professional PDF reports with custom graphics and premium design.
"""
import io
import logging
import math
from datetime import datetime
from collections import Counter

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework import views, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch, cm
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, 
    PageBreak, KeepTogether, Flowable
)
from reportlab.platypus.frames import Frame
from reportlab.platypus.doctemplate import PageTemplate, BaseDocTemplate
from reportlab.lib.enums import TA_CENTER, TA_LEFT, TA_RIGHT, TA_JUSTIFY
from reportlab.graphics.shapes import Drawing, Circle, Wedge, String, Rect, Line
from reportlab.graphics import renderPDF
from reportlab.pdfgen import canvas

from .brand_report_views import (
    _get_latest_scan_ids,
    _get_brand_indices_latest,
    _get_competitors,
    _compute_ai_score,
    _generate_playbook,
    BrandReportView,
    CategoryBrandIndex,
    CategoryBrandMention,
    CitationInstance
)

logger = logging.getLogger(__name__)

# Define custom colors
NAVY = colors.HexColor('#0F172A')
VIOLET = colors.HexColor('#8B5CF6')
SLATE = colors.HexColor('#64748B')
LIGHT_GRAY = colors.HexColor('#F1F5F9')
RED = colors.HexColor('#EF4444')
AMBER = colors.HexColor('#F59E0B')
GREEN = colors.HexColor('#22C55E')
WHITE = colors.white
DARK_GRAY = colors.HexColor('#374151')


def _get_score_color(score):
    """Return color based on AI score."""
    if score < 30:
        return RED
    elif score < 60:
        return AMBER
    else:
        return GREEN


def _get_mention_rate_color(mention_rate):
    """Return color based on mention rate."""
    if mention_rate > 30:
        return GREEN
    elif mention_rate > 10:
        return AMBER
    else:
        return RED


class ScoreGaugeFlowable(Flowable):
    """Custom flowable for circular score gauge."""
    
    def __init__(self, score, width=200, height=200):
        self.score = score
        self.width = width
        self.height = height
        
    def draw(self):
        cx = self.width / 2
        cy = self.height / 2
        outer_radius = min(cx, cy) - 20
        inner_radius = outer_radius - 15
        
        # Background ring (dark gray)
        self.canv.setFillColor(DARK_GRAY)
        self.canv.setStrokeColor(DARK_GRAY)
        self.canv.circle(cx, cy, outer_radius, fill=1, stroke=0)
        
        # Inner circle (white)
        self.canv.setFillColor(WHITE)
        self.canv.circle(cx, cy, inner_radius, fill=1, stroke=0)
        
        # Score arc - use a simple approach with multiple small arcs
        if self.score > 0:
            score_color = _get_score_color(self.score)
            self.canv.setFillColor(score_color)
            self.canv.setStrokeColor(score_color)
            
            # Draw score as a thick arc using stroke
            self.canv.setLineWidth(15)
            
            # Calculate angles
            start_angle = 90  # Start at top (90 degrees)
            end_angle = 90 - (self.score / 100) * 360  # Clockwise from top
            
            # Draw arc (approximate with lines)
            import math
            steps = max(int(abs(end_angle - start_angle) / 5), 1)
            for i in range(steps):
                angle1 = math.radians(start_angle - i * (start_angle - end_angle) / steps)
                angle2 = math.radians(start_angle - (i + 1) * (start_angle - end_angle) / steps)
                
                x1 = cx + (outer_radius - 7) * math.cos(angle1)
                y1 = cy + (outer_radius - 7) * math.sin(angle1)
                x2 = cx + (outer_radius - 7) * math.cos(angle2)
                y2 = cy + (outer_radius - 7) * math.sin(angle2)
                
                self.canv.line(x1, y1, x2, y2)
        
        # Score text in center
        self.canv.setFillColor(NAVY)
        self.canv.setFont("Helvetica-Bold", 36)
        score_text = f"{self.score:.0f}"
        text_width = self.canv.stringWidth(score_text, "Helvetica-Bold", 36)
        self.canv.drawString(cx - text_width/2, cy - 18, score_text)
        
        # "AI Score" label below
        self.canv.setFont("Helvetica", 12)
        self.canv.setFillColor(SLATE)
        label_text = "AI Score"
        label_width = self.canv.stringWidth(label_text, "Helvetica", 12)
        self.canv.drawString(cx - label_width/2, cy - 45, label_text)


class HorizontalBarChart(Flowable):
    """Custom horizontal bar chart flowable."""
    
    def __init__(self, data, width=400, height=300, max_bars=10):
        self.data = data[:max_bars]  # Limit number of bars
        self.width = width
        self.height = height
        self.bar_height = 25
        self.spacing = 5
        
    def draw(self):
        if not self.data:
            return
            
        max_value = max(item['value'] for item in self.data)
        if max_value == 0:
            max_value = 1
            
        y_pos = self.height - 30
        
        for item in self.data:
            # Bar background (light gray)
            self.canv.setFillColor(LIGHT_GRAY)
            self.canv.rect(150, y_pos, self.width - 200, self.bar_height, fill=1, stroke=0)
            
            # Actual bar
            bar_width = ((item['value'] / max_value) * (self.width - 200)) if max_value > 0 else 0
            bar_color = item.get('color', VIOLET)
            self.canv.setFillColor(bar_color)
            self.canv.rect(150, y_pos, bar_width, self.bar_height, fill=1, stroke=0)
            
            # Category/label text (left)
            self.canv.setFillColor(NAVY)
            self.canv.setFont("Helvetica", 10)
            label = item['label'][:20] + '...' if len(item['label']) > 20 else item['label']
            self.canv.drawString(10, y_pos + 8, label)
            
            # Value text (right)
            self.canv.setFillColor(NAVY)
            self.canv.setFont("Helvetica-Bold", 10)
            value_text = f"{item['value']:.1f}%" if item.get('is_percentage', True) else str(item['value'])
            self.canv.drawRightString(self.width - 10, y_pos + 8, value_text)
            
            y_pos -= (self.bar_height + self.spacing)


class MetricCard(Flowable):
    """Custom metric card flowable."""
    
    def __init__(self, title, value, width=120, height=80):
        self.title = title
        self.value = value
        self.width = width
        self.height = height
        
    def draw(self):
        # Card background
        self.canv.setFillColor(LIGHT_GRAY)
        self.canv.setStrokeColor(LIGHT_GRAY)
        self.canv.roundRect(0, 0, self.width, self.height, 5, fill=1, stroke=1)
        
        # Value (large, bold)
        self.canv.setFillColor(NAVY)
        self.canv.setFont("Helvetica-Bold", 24)
        value_width = self.canv.stringWidth(str(self.value), "Helvetica-Bold", 24)
        self.canv.drawString((self.width - value_width)/2, self.height - 35, str(self.value))
        
        # Title (small, gray)
        self.canv.setFillColor(SLATE)
        self.canv.setFont("Helvetica", 9)
        title_width = self.canv.stringWidth(self.title, "Helvetica", 9)
        self.canv.drawString((self.width - title_width)/2, 15, self.title)


class AccentBar(Flowable):
    """Violet accent bar for headers."""
    
    def __init__(self, width=400, height=4):
        self.width = width
        self.height = height
        
    def draw(self):
        self.canv.setFillColor(VIOLET)
        self.canv.rect(0, 0, self.width, self.height, fill=1, stroke=0)


class StackedBar(Flowable):
    """Stacked horizontal bar chart."""
    
    def __init__(self, segments, width=400, height=30, show_labels=True):
        self.segments = segments  # [{'label': str, 'value': float, 'color': color}]
        self.width = width
        self.height = height
        self.show_labels = show_labels
        
    def draw(self):
        total_value = sum(seg['value'] for seg in self.segments)
        if total_value == 0:
            return
            
        x_pos = 0
        
        for segment in self.segments:
            segment_width = (segment['value'] / total_value) * self.width
            
            # Draw segment
            self.canv.setFillColor(segment['color'])
            self.canv.rect(x_pos, 0, segment_width, self.height, fill=1, stroke=0)
            
            # Add label if segment is wide enough and labels are enabled
            if self.show_labels and segment_width > 40:
                self.canv.setFillColor(WHITE)
                self.canv.setFont("Helvetica-Bold", 8)
                label_text = f"{segment['label']} ({segment['value']:.0f})"
                text_width = self.canv.stringWidth(label_text, "Helvetica-Bold", 8)
                if text_width < segment_width - 5:
                    self.canv.drawString(x_pos + (segment_width - text_width)/2, self.height/2 - 4, label_text)
            
            x_pos += segment_width


def _create_cover_page_template():
    """Create cover page template with dark navy background."""
    def add_cover_background(canvas, doc):
        canvas.saveState()
        # Fill entire page with navy background
        canvas.setFillColor(NAVY)
        canvas.rect(0, 0, A4[0], A4[1], fill=1, stroke=0)
        canvas.restoreState()
    
    return PageTemplate(
        id='cover',
        frames=[Frame(72, 72, A4[0] - 144, A4[1] - 144, id='cover')],
        onPage=add_cover_background
    )


def _create_content_page_template():
    """Create content page template with footer."""
    def add_footer(canvas, doc):
        canvas.saveState()
        # Footer text
        canvas.setFont('Helvetica', 8)
        canvas.setFillColor(SLATE)
        canvas.drawString(72, 30, "ShifuHQ | AI Brand Intelligence")
        # Page number
        canvas.drawRightString(A4[0] - 72, 30, f"Page {canvas._pageNumber}")
        canvas.restoreState()
    
    return PageTemplate(
        id='content',
        frames=[Frame(72, 72, A4[0] - 144, A4[1] - 144, id='content')],
        onPage=add_footer
    )


def _generate_cover_page(brand_name, ai_score):
    """Generate premium cover page."""
    elements = []
    
    # ShifuHQ logo (large violet text)
    logo_style = ParagraphStyle(
        'LogoStyle',
        parent=getSampleStyleSheet()['Title'],
        fontSize=42,
        textColor=VIOLET,
        spaceAfter=10,
        alignment=TA_CENTER,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("ShifuHQ", logo_style))
    
    # Thin violet line
    elements.append(Spacer(1, 5))
    line_drawing = Drawing(400, 2)
    line_drawing.add(Rect(150, 0, 100, 2, fillColor=VIOLET, strokeColor=None))
    elements.append(line_drawing)
    elements.append(Spacer(1, 20))
    
    # Report title (elegant white)
    title_style = ParagraphStyle(
        'ReportTitle',
        parent=getSampleStyleSheet()['Normal'],
        fontSize=24,
        textColor=WHITE,
        spaceAfter=40,
        alignment=TA_CENTER,
        fontName='Helvetica'
    )
    elements.append(Paragraph("AI Brand Intelligence Report", title_style))
    
    # Brand name (HUGE white bold)
    brand_style = ParagraphStyle(
        'BrandName',
        parent=getSampleStyleSheet()['Normal'],
        fontSize=52,
        textColor=WHITE,
        spaceAfter=60,
        alignment=TA_CENTER,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph(brand_name, brand_style))
    
    # Score gauge (centered)
    score_gauge = ScoreGaugeFlowable(ai_score, width=200, height=200)
    elements.append(score_gauge)
    elements.append(Spacer(1, 60))
    
    # Date and confidential
    date_style = ParagraphStyle(
        'DateStyle',
        parent=getSampleStyleSheet()['Normal'],
        fontSize=12,
        textColor=SLATE,
        spaceAfter=5,
        alignment=TA_CENTER
    )
    current_date = datetime.now().strftime("%B %d, %Y")
    elements.append(Paragraph(f"Generated on {current_date}", date_style))
    elements.append(Paragraph("Confidential", date_style))
    
    elements.append(Spacer(1, 30))
    
    # Website footer
    footer_style = ParagraphStyle(
        'FooterStyle',
        parent=getSampleStyleSheet()['Normal'],
        fontSize=10,
        textColor=SLATE,
        alignment=TA_CENTER
    )
    elements.append(Paragraph("shifuhq.com", footer_style))
    
    elements.append(PageBreak())
    return elements


def _generate_executive_summary(brand_data):
    """Generate executive summary with metric cards."""
    elements = []
    
    # Header with accent bar
    elements.append(AccentBar(width=60))
    elements.append(Spacer(1, 5))
    
    header_style = ParagraphStyle(
        'Header',
        parent=getSampleStyleSheet()['Heading1'],
        fontSize=28,
        textColor=NAVY,
        spaceAfter=30,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("Executive Summary", header_style))
    
    scorecard = brand_data['scorecard']
    
    # Score badge (top right would be complex, let's do a prominent display)
    score_badge_style = ParagraphStyle(
        'ScoreBadge',
        parent=getSampleStyleSheet()['Normal'],
        fontSize=18,
        textColor=_get_score_color(scorecard['ai_score']),
        spaceAfter=20,
        alignment=TA_RIGHT,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph(f"AI Score: {scorecard['ai_score']:.0f}/100", score_badge_style))
    
    # Create 2x2 grid of metric cards using a table
    card_data = [
        [f"{scorecard['ai_score']:.0f}/100", f"#{scorecard['overall_rank']}"],
        [f"{scorecard['categories_present']}", f"{scorecard['total_mentions']:,}"]
    ]
    
    card_labels = [
        ["AI Score", f"of {scorecard['total_brands']} brands"],
        [f"of {scorecard['total_categories']} categories", "Total Mentions"]
    ]
    
    # Create metric cards table
    metrics_table = Table([
        [f"{scorecard['ai_score']:.0f}/100\nAI Score", f"#{scorecard['overall_rank']}\nof {scorecard['total_brands']} brands"],
        [f"{scorecard['categories_present']}\nof {scorecard['total_categories']} categories", f"{scorecard['total_mentions']:,}\nTotal Mentions"]
    ], colWidths=[2.5*inch, 2.5*inch], rowHeights=[1*inch, 1*inch])
    
    metrics_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), LIGHT_GRAY),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 16),
        ('TEXTCOLOR', (0, 0), (-1, -1), NAVY),
        ('GRID', (0, 0), (-1, -1), 2, WHITE),
        ('ROUNDEDCORNERS', [5, 5, 5, 5]),
    ]))
    elements.append(metrics_table)
    elements.append(Spacer(1, 30))
    
    # Verdict box
    verdict_style = ParagraphStyle(
        'Verdict',
        parent=getSampleStyleSheet()['Normal'],
        fontSize=14,
        textColor=NAVY,
        alignment=TA_JUSTIFY,
        spaceAfter=10,
        leftIndent=20,
        rightIndent=20,
        fontName='Helvetica-Bold'
    )
    
    # Create verdict box with light violet background
    verdict_table = Table([[scorecard['verdict']]], colWidths=[5*inch])
    verdict_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F3E8FF')),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 12),
        ('TEXTCOLOR', (0, 0), (-1, -1), NAVY),
        ('LEFTPADDING', (0, 0), (-1, -1), 20),
        ('RIGHTPADDING', (0, 0), (-1, -1), 20),
        ('TOPPADDING', (0, 0), (-1, -1), 15),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 15),
        ('LINEABOVE', (0, 0), (-1, -1), 4, VIOLET),
    ]))
    elements.append(verdict_table)
    elements.append(Spacer(1, 20))
    
    # Summary paragraph
    ai_score = scorecard['ai_score']
    best_category = ""
    best_mr = 0
    
    if brand_data['category_heatmap']:
        best_cat = sorted(brand_data['category_heatmap'], key=lambda x: x['mention_rate'], reverse=True)[0]
        best_category = best_cat['category']
        best_mr = best_cat['mention_rate']
    
    if ai_score < 30:
        summary_text = f"{brand_data['brand_name']} has critically low AI visibility. When consumers ask AI assistants for product recommendations in your categories, AI rarely mentions your brand. Your strongest category is {best_category} at {best_mr:.1f}% mention rate."
    elif ai_score < 60:
        summary_text = f"{brand_data['brand_name']} has moderate AI visibility. AI mentions you but doesn't consistently recommend you. Your strongest showing is {best_category} at {best_mr:.1f}%."
    else:
        summary_text = f"{brand_data['brand_name']} has strong AI visibility. AI actively recommends you across multiple categories, with {best_category} leading at {best_mr:.1f}% mention rate."
    
    summary_style = ParagraphStyle(
        'Summary',
        parent=getSampleStyleSheet()['Normal'],
        fontSize=12,
        textColor=SLATE,
        alignment=TA_JUSTIFY,
        spaceAfter=20
    )
    elements.append(Paragraph(summary_text, summary_style))
    
    elements.append(PageBreak())
    return elements


def _generate_category_performance(brand_data):
    """Generate category performance with horizontal bars."""
    elements = []
    
    # Header with accent bar
    elements.append(AccentBar(width=60))
    elements.append(Spacer(1, 5))
    
    header_style = ParagraphStyle(
        'Header',
        parent=getSampleStyleSheet()['Heading1'],
        fontSize=28,
        textColor=NAVY,
        spaceAfter=30,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("Category Performance", header_style))
    
    # Category performance as horizontal bars
    heatmap = brand_data['category_heatmap']
    
    if heatmap:
        bar_data = []
        for item in heatmap[:8]:  # Top 8 categories
            mr = item['mention_rate']
            bar_data.append({
                'label': f"{item['category']} (#{item['rank']}/{item['total_brands']})",
                'value': mr,
                'color': _get_mention_rate_color(mr),
                'is_percentage': True
            })
        
        category_bars = HorizontalBarChart(bar_data, width=500, height=300)
        elements.append(category_bars)
    
    elements.append(Spacer(1, 40))
    
    # Visibility Gap section
    gap_header_style = ParagraphStyle(
        'GapHeader',
        parent=getSampleStyleSheet()['Heading2'],
        fontSize=20,
        textColor=NAVY,
        spaceAfter=20,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("Visibility Gap Analysis", gap_header_style))
    
    visibility_gap = brand_data['visibility_gap'][:5] if brand_data['visibility_gap'] else []
    
    if visibility_gap:
        for gap in visibility_gap:
            # Category name
            cat_style = ParagraphStyle(
                'CategoryGap',
                parent=getSampleStyleSheet()['Normal'],
                fontSize=12,
                textColor=NAVY,
                spaceAfter=5,
                fontName='Helvetica-Bold'
            )
            elements.append(Paragraph(f"{gap['category']}", cat_style))
            
            # Side-by-side bars: your brand vs competitor
            segments = [
                {'label': brand_data['brand_name'], 'value': gap['brand_mr'], 'color': VIOLET},
                {'label': gap['top_competitor'], 'value': gap['competitor_mr'], 'color': DARK_GRAY}
            ]
            
            gap_bar = StackedBar(segments, width=400, height=25, show_labels=False)
            elements.append(gap_bar)
            
            # Gap text
            gap_style = ParagraphStyle(
                'GapText',
                parent=getSampleStyleSheet()['Normal'],
                fontSize=10,
                textColor=SLATE,
                spaceAfter=15
            )
            elements.append(Paragraph(f"You: {gap['brand_mr']:.1f}% | {gap['top_competitor']}: {gap['competitor_mr']:.1f}% | Gap: -{gap['gap']:.1f}%", gap_style))
    
    elements.append(PageBreak())
    return elements


def _generate_trust_analysis(brand_data):
    """Generate trust analysis with stacked bars."""
    elements = []
    
    # Header with accent bar
    elements.append(AccentBar(width=60))
    elements.append(Spacer(1, 5))
    
    header_style = ParagraphStyle(
        'Header',
        parent=getSampleStyleSheet()['Heading1'],
        fontSize=28,
        textColor=NAVY,
        spaceAfter=30,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("How AI Categorizes Your Brand", header_style))
    
    trust = brand_data['trust_analysis']
    
    # Horizontal stacked bar showing proportions
    total_all = trust['recommended'] + trust['compared'] + trust['warned'] + trust['listed']
    
    if total_all > 0:
        segments = [
            {'label': 'Recommended', 'value': trust['recommended'], 'color': GREEN},
            {'label': 'Compared', 'value': trust['compared'], 'color': colors.HexColor('#3B82F6')},
            {'label': 'Listed', 'value': trust['listed'], 'color': SLATE},
            {'label': 'Warned', 'value': trust['warned'], 'color': RED}
        ]
        
        trust_bar = StackedBar(segments, width=500, height=40, show_labels=True)
        elements.append(trust_bar)
        elements.append(Spacer(1, 30))
        
        # Legend/breakdown
        breakdown_style = ParagraphStyle(
            'Breakdown',
            parent=getSampleStyleSheet()['Normal'],
            fontSize=11,
            textColor=SLATE,
            spaceAfter=5
        )
        
        for segment in segments:
            pct = (segment['value'] / total_all) * 100
            elements.append(Paragraph(f"• {segment['label']}: {segment['value']} ({pct:.1f}%)", breakdown_style))
        
        elements.append(Spacer(1, 30))
    
    # Trust score comparison
    comp_header_style = ParagraphStyle(
        'CompHeader',
        parent=getSampleStyleSheet()['Heading2'],
        fontSize=20,
        textColor=NAVY,
        spaceAfter=20,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("Trust Score vs Competitors", comp_header_style))
    
    # Create comparison bars
    comp_data = [
        {
            'label': f"{brand_data['brand_name']} (You)",
            'value': trust['brand_trust_score'],
            'color': VIOLET,
            'is_percentage': False
        }
    ]
    
    for comp in trust.get('competitors', [])[:3]:
        comp_data.append({
            'label': comp['name'],
            'value': comp['trust_score'],
            'color': DARK_GRAY,
            'is_percentage': False
        })
    
    if comp_data:
        comp_bars = HorizontalBarChart(comp_data, width=500, height=150)
        elements.append(comp_bars)
    
    elements.append(Spacer(1, 30))
    
    # Insight box
    insight_style = ParagraphStyle(
        'Insight',
        parent=getSampleStyleSheet()['Normal'],
        fontSize=12,
        textColor=NAVY,
        alignment=TA_JUSTIFY,
        spaceAfter=10,
        leftIndent=20,
        rightIndent=20
    )
    
    rec_pct = (trust['recommended'] / total_all * 100) if total_all > 0 else 0
    insight_text = f"💡 AI recommends {brand_data['brand_name']} {trust['brand_recommended_pct']:.1f}% of the time when mentioned, compared to {rec_pct:.0f}% across all brand interactions."
    
    insight_table = Table([[insight_text]], colWidths=[5*inch])
    insight_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F0F9FF')),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 0), (-1, -1), 11),
        ('TEXTCOLOR', (0, 0), (-1, -1), NAVY),
        ('LEFTPADDING', (0, 0), (-1, -1), 15),
        ('RIGHTPADDING', (0, 0), (-1, -1), 15),
        ('TOPPADDING', (0, 0), (-1, -1), 10),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
        ('LINEABOVE', (0, 0), (-1, -1), 3, colors.HexColor('#0EA5E9')),
    ]))
    elements.append(insight_table)
    
    elements.append(PageBreak())
    return elements


def _generate_citation_intelligence(brand_data):
    """Generate citation intelligence with bar charts."""
    elements = []
    
    # Header with accent bar
    elements.append(AccentBar(width=60))
    elements.append(Spacer(1, 5))
    
    header_style = ParagraphStyle(
        'Header',
        parent=getSampleStyleSheet()['Heading1'],
        fontSize=28,
        textColor=NAVY,
        spaceAfter=30,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("Where AI Gets Its Information", header_style))
    
    citation_map = brand_data['citation_map']
    
    # Source type breakdown as horizontal bars
    if citation_map.get('type_breakdown'):
        source_data = []
        for item in citation_map['type_breakdown']:
            source_data.append({
                'label': item['type'].title(),
                'value': item['pct'],
                'color': VIOLET,
                'is_percentage': True
            })
        
        if source_data:
            source_bars = HorizontalBarChart(source_data, width=500, height=200)
            elements.append(source_bars)
            elements.append(Spacer(1, 30))
    
    # Top domains section
    domain_header_style = ParagraphStyle(
        'DomainHeader',
        parent=getSampleStyleSheet()['Heading2'],
        fontSize=20,
        textColor=NAVY,
        spaceAfter=20,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("Top Citation Domains", domain_header_style))
    
    if citation_map.get('top_domains'):
        for i, domain in enumerate(citation_map['top_domains'][:10], 1):
            # Domain item
            domain_style = ParagraphStyle(
                'DomainItem',
                parent=getSampleStyleSheet()['Normal'],
                fontSize=11,
                textColor=NAVY,
                spaceAfter=3,
                fontName='Helvetica-Bold'
            )
            
            type_style = ParagraphStyle(
                'TypeBadge',
                parent=getSampleStyleSheet()['Normal'],
                fontSize=9,
                textColor=WHITE,
                backColor=VIOLET,
                spaceAfter=5
            )
            
            elements.append(Paragraph(f"{i}. {domain['domain']}", domain_style))
            elements.append(Paragraph(f"  {domain['type'].upper()}  ", type_style))
            
            # Mini bar for citation count
            if citation_map['total_citations'] > 0:
                bar_width = (domain['count'] / citation_map['total_citations']) * 300
                mini_bar = Drawing(400, 10)
                mini_bar.add(Rect(0, 2, bar_width, 6, fillColor=VIOLET, strokeColor=None))
                mini_bar.add(String(bar_width + 10, 0, f"{domain['count']} citations", fontSize=9, fillColor=SLATE))
                elements.append(mini_bar)
            
            elements.append(Spacer(1, 5))
    
    # Competitor citations (if available)
    if brand_data.get('competitor_citations'):
        comp_cit_header = ParagraphStyle(
            'CompCitHeader',
            parent=getSampleStyleSheet()['Heading2'],
            fontSize=20,
            textColor=NAVY,
            spaceAfter=20,
            fontName='Helvetica-Bold'
        )
        elements.append(Paragraph("Competitor Citation Comparison", comp_cit_header))
        
        comp_cit_data = []
        for comp in brand_data['competitor_citations'][:5]:
            comp_cit_data.append({
                'label': comp['competitor'],
                'value': comp['total_citations'],
                'color': DARK_GRAY,
                'is_percentage': False
            })
        
        # Add your brand for comparison
        comp_cit_data.insert(0, {
            'label': f"{brand_data['brand_name']} (You)",
            'value': citation_map['total_citations'],
            'color': VIOLET,
            'is_percentage': False
        })
        
        if comp_cit_data:
            comp_cit_bars = HorizontalBarChart(comp_cit_data, width=500, height=200)
            elements.append(comp_cit_bars)
    
    elements.append(PageBreak())
    return elements


def _generate_playbook(brand_data):
    """Generate actionable playbook with styled cards."""
    elements = []
    
    # Header with accent bar
    elements.append(AccentBar(width=60))
    elements.append(Spacer(1, 5))
    
    header_style = ParagraphStyle(
        'Header',
        parent=getSampleStyleSheet()['Heading1'],
        fontSize=28,
        textColor=NAVY,
        spaceAfter=30,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("Your AI Visibility Playbook", header_style))
    
    playbook = brand_data['playbook']
    
    for i, item in enumerate(playbook, 1):
        # Create a styled card for each playbook item
        
        # Priority badge color
        priority_color = RED if item['priority'].upper() in ['CRITICAL', 'URGENT'] else AMBER
        
        # Card with number circle and content
        card_table = Table([
            [
                str(i),  # Number
                item['priority'].upper(),  # Priority badge
                item['action']  # Action title
            ],
            [
                "",  # Empty for number
                "",  # Empty for priority
                item['detail']  # Detail text
            ],
            [
                "",  # Empty for number  
                "",  # Empty for priority
                f"Expected Impact: {item['impact']}"  # Impact
            ]
        ], colWidths=[0.5*inch, 1*inch, 4*inch], rowHeights=[0.4*inch, None, 0.3*inch])
        
        card_table.setStyle(TableStyle([
            # Number circle (first column, first row)
            ('BACKGROUND', (0, 0), (0, 0), NAVY),
            ('TEXTCOLOR', (0, 0), (0, 0), WHITE),
            ('ALIGN', (0, 0), (0, 0), 'CENTER'),
            ('VALIGN', (0, 0), (0, 0), 'MIDDLE'),
            ('FONTNAME', (0, 0), (0, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (0, 0), (0, 0), 16),
            ('ROUNDEDCORNERS', [20, 20, 20, 20]),
            
            # Priority badge (second column, first row)
            ('BACKGROUND', (1, 0), (1, 0), priority_color),
            ('TEXTCOLOR', (1, 0), (1, 0), WHITE),
            ('ALIGN', (1, 0), (1, 0), 'CENTER'),
            ('VALIGN', (1, 0), (1, 0), 'MIDDLE'),
            ('FONTNAME', (1, 0), (1, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (1, 0), (1, 0), 9),
            
            # Action title (third column, first row)
            ('TEXTCOLOR', (2, 0), (2, 0), NAVY),
            ('ALIGN', (2, 0), (2, 0), 'LEFT'),
            ('VALIGN', (2, 0), (2, 0), 'MIDDLE'),
            ('FONTNAME', (2, 0), (2, 0), 'Helvetica-Bold'),
            ('FONTSIZE', (2, 0), (2, 0), 14),
            
            # Detail text (third column, second row)
            ('TEXTCOLOR', (2, 1), (2, 1), SLATE),
            ('ALIGN', (2, 1), (2, 1), 'LEFT'),
            ('VALIGN', (2, 1), (2, 1), 'TOP'),
            ('FONTNAME', (2, 1), (2, 1), 'Helvetica'),
            ('FONTSIZE', (2, 1), (2, 1), 11),
            
            # Impact text (third column, third row)
            ('TEXTCOLOR', (2, 2), (2, 2), GREEN),
            ('ALIGN', (2, 2), (2, 2), 'LEFT'),
            ('VALIGN', (2, 2), (2, 2), 'MIDDLE'),
            ('FONTNAME', (2, 2), (2, 2), 'Helvetica-Bold'),
            ('FONTSIZE', (2, 2), (2, 2), 10),
            
            # Overall card styling
            ('BACKGROUND', (0, 0), (-1, -1), LIGHT_GRAY),
            ('GRID', (0, 0), (-1, -1), 1, WHITE),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('RIGHTPADDING', (0, 0), (-1, -1), 10),
            ('TOPPADDING', (0, 0), (-1, -1), 8),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 8),
        ]))
        
        elements.append(card_table)
        elements.append(Spacer(1, 20))
    
    elements.append(PageBreak())
    return elements


def _generate_about_page():
    """Generate about ShifuHQ page with CTA."""
    elements = []
    
    # Header with accent bar
    elements.append(AccentBar(width=60))
    elements.append(Spacer(1, 5))
    
    header_style = ParagraphStyle(
        'Header',
        parent=getSampleStyleSheet()['Heading1'],
        fontSize=28,
        textColor=NAVY,
        spaceAfter=30,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("About ShifuHQ", header_style))
    
    # Description
    desc_style = ParagraphStyle(
        'Description',
        parent=getSampleStyleSheet()['Normal'],
        fontSize=12,
        textColor=SLATE,
        alignment=TA_JUSTIFY,
        spaceAfter=40
    )
    description = """ShifuHQ monitors how AI assistants recommend brands across categories. We track every recommendation, trace every citation source, and provide actionable intelligence to improve your AI visibility.
    
    As AI becomes the primary way consumers discover products, your brand's visibility in AI recommendations determines your future market share. We help you understand where you stand and what to do about it."""
    elements.append(Paragraph(description, desc_style))
    
    # "What We Offer" section
    offer_header_style = ParagraphStyle(
        'OfferHeader',
        parent=getSampleStyleSheet()['Heading2'],
        fontSize=20,
        textColor=NAVY,
        spaceAfter=20,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("What We Offer", offer_header_style))
    
    # 2x2 grid of service cards
    services_table = Table([
        ["Weekly AI Monitoring", "Competitive Intelligence"],
        ["Optimization Playbook", "Dedicated Brand Scans"]
    ], colWidths=[2.5*inch, 2.5*inch], rowHeights=[1*inch, 1*inch])
    
    services_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#F8FAFC')),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 12),
        ('TEXTCOLOR', (0, 0), (-1, -1), NAVY),
        ('GRID', (0, 0), (-1, -1), 2, WHITE),
        ('LEFTPADDING', (0, 0), (-1, -1), 15),
        ('RIGHTPADDING', (0, 0), (-1, -1), 15),
        ('TOPPADDING', (0, 0), (-1, -1), 20),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 20),
    ]))
    elements.append(services_table)
    
    elements.append(Spacer(1, 60))
    
    # Large CTA
    cta_style = ParagraphStyle(
        'CTA',
        parent=getSampleStyleSheet()['Heading1'],
        fontSize=24,
        textColor=VIOLET,
        alignment=TA_CENTER,
        spaceAfter=30,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("Ready to improve your AI visibility?", cta_style))
    
    # Contact info
    contact_style = ParagraphStyle(
        'Contact',
        parent=getSampleStyleSheet()['Normal'],
        fontSize=16,
        textColor=NAVY,
        alignment=TA_CENTER,
        spaceAfter=20,
        fontName='Helvetica-Bold'
    )
    elements.append(Paragraph("shifuhq.com | hello@shifuhq.com", contact_style))
    
    # Built in India
    india_style = ParagraphStyle(
        'India',
        parent=getSampleStyleSheet()['Normal'],
        fontSize=12,
        textColor=SLATE,
        alignment=TA_CENTER,
        spaceAfter=20
    )
    elements.append(Paragraph("Built in India 🇮🇳", india_style))
    
    return elements


class CustomDocTemplate(BaseDocTemplate):
    """Custom document template to handle multiple page templates."""
    
    def __init__(self, filename, **kwargs):
        BaseDocTemplate.__init__(self, filename, **kwargs)
        
        # Add page templates
        self.addPageTemplates([
            _create_cover_page_template(),
            _create_content_page_template()
        ])


def generate_brand_pdf_report(brand_name):
    """Generate complete premium PDF report for a brand."""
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
    
    # Create PDF buffer
    buffer = io.BytesIO()
    
    # Create custom document
    doc = CustomDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=72,
        leftMargin=72,
        topMargin=72,
        bottomMargin=72
    )
    
    # Build story (all page elements)
    story = []
    
    # Generate all pages
    ai_score = brand_data['scorecard']['ai_score']
    
    # Cover page (uses cover template)
    story.extend(_generate_cover_page(brand_name, ai_score))
    
    # Switch to content template for remaining pages
    story.append(PageBreak())  # This will trigger template change
    
    # Content pages (use content template)
    story.extend(_generate_executive_summary(brand_data))
    story.extend(_generate_category_performance(brand_data))
    story.extend(_generate_trust_analysis(brand_data))
    story.extend(_generate_citation_intelligence(brand_data))
    story.extend(_generate_playbook(brand_data))
    story.extend(_generate_about_page())
    
    # Build PDF
    doc.build(story)
    
    # Get PDF data
    pdf_data = buffer.getvalue()
    buffer.close()
    
    return pdf_data


class BrandPDFReportView(views.APIView):
    """GET /api/category/dashboard/brands/<brand_name>/report/pdf/"""
    permission_classes = [AllowAny]
    
    def get(self, request, brand_name):
        try:
            pdf_data = generate_brand_pdf_report(brand_name)
            
            response = HttpResponse(pdf_data, content_type='application/pdf')
            filename = f"ShifuHQ-BrandReport-{brand_name.replace(' ', '')}.pdf"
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