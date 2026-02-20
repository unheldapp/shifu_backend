import csv
import json  # noqa: F811
import os
import logging
from io import StringIO, BytesIO
from django.conf import settings
from django.utils import timezone
from django.db.models import Count, Avg, Q

from .models import GeneratedReport

logger = logging.getLogger(__name__)

# PDF imports
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch, mm
from reportlab.platypus import (
    SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer,
    PageBreak, HRFlowable,
)
from reportlab.lib.enums import TA_LEFT, TA_CENTER, TA_RIGHT


class ReportGenerationService:

    REPORTS_DIR = os.path.join(settings.MEDIA_ROOT, 'reports')

    def __init__(self):
        os.makedirs(self.REPORTS_DIR, exist_ok=True)

    # ── Public entry points ──────────────────────────────────────────

    def generate_csv_report(self, brand, report_type, parameters=None):
        parameters = parameters or {}
        report = GeneratedReport.objects.create(
            brand=brand,
            report_type=report_type,
            format='csv',
            title=f"{brand.name} - {report_type.replace('_', ' ').title()}",
            parameters=parameters,
            status='generating',
        )
        try:
            rows, headers = self._get_report_data(brand, report_type, parameters)
            filename = f"{brand.brand_id}_{report_type}_{timezone.now().strftime('%Y%m%d_%H%M%S')}.csv"
            filepath = os.path.join(self.REPORTS_DIR, filename)

            with open(filepath, 'w', newline='', encoding='utf-8') as f:
                writer = csv.writer(f)
                writer.writerow(headers)
                writer.writerows(rows)

            file_size = os.path.getsize(filepath)
            report.file_path = filepath
            report.file_size = file_size
            report.status = 'completed'
            report.generated_at = timezone.now()
            report.save()
            return report
        except Exception as exc:
            logger.exception("CSV report generation failed")
            report.status = 'failed'
            report.error_message = str(exc)
            report.save()
            return report

    def generate_json_report(self, brand, report_type, parameters=None):
        parameters = parameters or {}
        report = GeneratedReport.objects.create(
            brand=brand,
            report_type=report_type,
            format='json',
            title=f"{brand.name} - {report_type.replace('_', ' ').title()}",
            parameters=parameters,
            status='generating',
        )
        try:
            rows, headers = self._get_report_data(brand, report_type, parameters)
            data = [dict(zip(headers, row)) for row in rows]

            filename = f"{brand.brand_id}_{report_type}_{timezone.now().strftime('%Y%m%d_%H%M%S')}.json"
            filepath = os.path.join(self.REPORTS_DIR, filename)

            with open(filepath, 'w', encoding='utf-8') as f:
                json.dump({'brand': brand.name, 'report_type': report_type, 'generated_at': timezone.now().isoformat(), 'data': data}, f, indent=2, default=str)

            file_size = os.path.getsize(filepath)
            report.file_path = filepath
            report.file_size = file_size
            report.status = 'completed'
            report.generated_at = timezone.now()
            report.save()
            return report
        except Exception as exc:
            logger.exception("JSON report generation failed")
            report.status = 'failed'
            report.error_message = str(exc)
            report.save()
            return report

    def generate_pdf_report(self, brand, report_type, parameters=None):
        parameters = parameters or {}
        report = GeneratedReport.objects.create(
            brand=brand,
            report_type=report_type,
            format='pdf',
            title=f"{brand.name} - {report_type.replace('_', ' ').title()}",
            parameters=parameters,
            status='generating',
        )
        try:
            rows, headers = self._get_report_data(brand, report_type, parameters)
            filename = f"{brand.brand_id}_{report_type}_{timezone.now().strftime('%Y%m%d_%H%M%S')}.pdf"
            filepath = os.path.join(self.REPORTS_DIR, filename)

            self._build_pdf(filepath, brand, report_type, headers, rows)

            file_size = os.path.getsize(filepath)
            report.file_path = filepath
            report.file_size = file_size
            report.status = 'completed'
            report.generated_at = timezone.now()
            report.save()
            return report
        except Exception as exc:
            logger.exception("PDF report generation failed")
            report.status = 'failed'
            report.error_message = str(exc)
            report.save()
            return report

    # ── PDF builder ───────────────────────────────────────────────────

    def _build_pdf(self, filepath, brand, report_type, headers, rows):
        """Build a styled PDF report using reportlab."""
        # Use landscape for wide tables
        use_landscape = len(headers) > 6
        page_size = landscape(A4) if use_landscape else A4

        doc = SimpleDocTemplate(
            filepath,
            pagesize=page_size,
            topMargin=20 * mm,
            bottomMargin=20 * mm,
            leftMargin=15 * mm,
            rightMargin=15 * mm,
        )

        styles = getSampleStyleSheet()

        # Custom styles
        title_style = ParagraphStyle(
            'ReportTitle', parent=styles['Title'],
            fontSize=22, textColor=colors.HexColor('#1a1a2e'),
            spaceAfter=4,
        )
        subtitle_style = ParagraphStyle(
            'ReportSubtitle', parent=styles['Normal'],
            fontSize=11, textColor=colors.HexColor('#6b7280'),
            spaceAfter=20,
        )
        section_style = ParagraphStyle(
            'SectionTitle', parent=styles['Heading2'],
            fontSize=13, textColor=colors.HexColor('#1a1a2e'),
            spaceBefore=16, spaceAfter=8,
        )
        body_style = ParagraphStyle(
            'BodyText', parent=styles['Normal'],
            fontSize=9, textColor=colors.HexColor('#374151'),
            leading=12,
        )
        footer_style = ParagraphStyle(
            'Footer', parent=styles['Normal'],
            fontSize=7, textColor=colors.HexColor('#9ca3af'),
            alignment=TA_CENTER,
        )

        elements = []

        # ── Header ──
        report_label = report_type.replace('_', ' ').title()
        generated_at = timezone.now().strftime('%B %d, %Y at %H:%M')

        elements.append(Paragraph(f"{brand.name}", title_style))
        elements.append(Paragraph(f"{report_label} Report", ParagraphStyle(
            'TypeLabel', parent=styles['Heading3'],
            fontSize=14, textColor=colors.HexColor('#2563eb'),
            spaceAfter=6,
        )))
        elements.append(Paragraph(f"Generated {generated_at}", subtitle_style))
        elements.append(HRFlowable(
            width="100%", thickness=1,
            color=colors.HexColor('#e5e7eb'), spaceAfter=16,
        ))

        # ── Summary stats ──
        elements.append(Paragraph("Summary", section_style))
        elements.append(Paragraph(
            f"This report contains <b>{len(rows)}</b> data rows across "
            f"<b>{len(headers)}</b> dimensions.",
            body_style,
        ))
        elements.append(Spacer(1, 12))

        # ── Data Table ──
        if rows:
            elements.append(Paragraph("Data", section_style))

            # Truncate cell text for readability
            def _cell(val, max_len=60):
                s = str(val) if val is not None else ''
                if len(s) > max_len:
                    return Paragraph(s[:max_len] + '...', ParagraphStyle(
                        'CellText', fontSize=7, leading=9,
                        textColor=colors.HexColor('#374151'),
                    ))
                return Paragraph(s, ParagraphStyle(
                    'CellText', fontSize=7, leading=9,
                    textColor=colors.HexColor('#374151'),
                ))

            header_paras = [
                Paragraph(str(h).replace('_', ' ').title(), ParagraphStyle(
                    'HeaderCell', fontSize=7, leading=9,
                    textColor=colors.white, fontName='Helvetica-Bold',
                ))
                for h in headers
            ]

            table_data = [header_paras]
            for row in rows[:200]:  # Cap at 200 rows for PDF
                table_data.append([_cell(v) for v in row])

            # Calculate column widths
            avail_width = page_size[0] - 30 * mm
            n_cols = len(headers)
            col_width = avail_width / n_cols

            table = Table(table_data, colWidths=[col_width] * n_cols, repeatRows=1)
            table.setStyle(TableStyle([
                # Header row
                ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1e3a5f')),
                ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
                ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
                ('FONTSIZE', (0, 0), (-1, 0), 7),
                ('BOTTOMPADDING', (0, 0), (-1, 0), 6),
                ('TOPPADDING', (0, 0), (-1, 0), 6),
                # Data rows
                ('FONTSIZE', (0, 1), (-1, -1), 7),
                ('TOPPADDING', (0, 1), (-1, -1), 4),
                ('BOTTOMPADDING', (0, 1), (-1, -1), 4),
                ('LEFTPADDING', (0, 0), (-1, -1), 4),
                ('RIGHTPADDING', (0, 0), (-1, -1), 4),
                # Alternating row colors
                ('ROWBACKGROUNDS', (0, 1), (-1, -1), [
                    colors.HexColor('#ffffff'),
                    colors.HexColor('#f9fafb'),
                ]),
                # Grid
                ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e5e7eb')),
                ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ]))
            elements.append(table)

            if len(rows) > 200:
                elements.append(Spacer(1, 8))
                elements.append(Paragraph(
                    f"<i>Showing 200 of {len(rows)} rows. "
                    f"Export as CSV for the full dataset.</i>",
                    ParagraphStyle('Note', fontSize=8, textColor=colors.HexColor('#9ca3af')),
                ))
        else:
            elements.append(Paragraph(
                "No data available for this report type.",
                body_style,
            ))

        # ── Footer ──
        elements.append(Spacer(1, 24))
        elements.append(HRFlowable(
            width="100%", thickness=0.5,
            color=colors.HexColor('#e5e7eb'), spaceAfter=8,
        ))
        elements.append(Paragraph(
            f"{brand.name} &bull; {report_label} Report &bull; {generated_at} &bull; Confidential",
            footer_style,
        ))

        doc.build(elements)

    # ── Data extraction per report type ──────────────────────────────

    def _get_report_data(self, brand, report_type, parameters):
        method = getattr(self, f'_data_{report_type}', None)
        if not method:
            raise ValueError(f"Unknown report type: {report_type}")
        return method(brand, parameters)

    def _resolve_run(self, brand, parameters):
        """Resolve a specific sampling run from parameters, or return None for latest."""
        from app.sampling.models import SamplingRun
        run_id = parameters.get('sampling_run_id')
        if run_id:
            try:
                return SamplingRun.objects.get(id=run_id, decision_space__brand=brand)
            except SamplingRun.DoesNotExist:
                pass
        return None

    def _data_brand_overview(self, brand, parameters):
        from app.decisionspace.models import DecisionSpace, DecisionPrompt
        from app.influence.models import InfluenceScore

        headers = [
            'brand_name', 'industry', 'category', 'target_market',
            'decision_space', 'stage', 'dimension', 'prompt_count',
            'influence_score', 'last_run_date',
        ]
        rows = []
        run = self._resolve_run(brand, parameters)
        for ds in DecisionSpace.objects.filter(brand=brand, is_active=True):
            # Scope influence score to specific run if provided
            influence_qs = InfluenceScore.objects.filter(
                brand=brand, decision_space=ds, level='overall'
            )
            if run:
                influence_qs = influence_qs.filter(sampling_run=run)
            latest_influence = influence_qs.order_by('-created_at').first()

            if run:
                last_run = run
            else:
                last_run = ds.sampling_runs.order_by('-created_at').first()

            for stage in ds.stages.all().order_by('order'):
                for dim in stage.dimensions.all():
                    prompt_count = dim.prompts.count()
                    rows.append([
                        brand.name,
                        brand.get_industry_display(),
                        brand.specific_category,
                        ds.target_market,
                        f"{ds.brand.name} v{ds.version}",
                        stage.name,
                        dim.name,
                        prompt_count,
                        float(latest_influence.normalized_score) if latest_influence else '',
                        last_run.created_at.isoformat() if last_run else '',
                    ])
        return rows, headers

    def _data_competitive_intelligence(self, brand, parameters):
        from app.competitor.models import CompetitorAnalysis
        from app.sampling.models import SamplingRun

        headers = [
            'competitor_name', 'competitor_type', 'mention_count',
            'share_of_voice', 'win_rate', 'influence_score',
            'positive_mentions', 'neutral_mentions', 'negative_mentions',
            'ranked_above_brand', 'ranked_below_brand',
        ]
        rows = []

        target_run = self._resolve_run(brand, parameters)
        if not target_run:
            target_run = SamplingRun.objects.filter(
                decision_space__brand=brand, status='completed',
            ).order_by('-created_at').first()

        if not target_run:
            return rows, headers

        analyses = CompetitorAnalysis.objects.filter(
            sampling_run=target_run, brand=brand,
        ).select_related('competitor').order_by('-share_of_voice')

        # Fall back to most recent run with competitor data
        if not analyses.exists():
            fallback_run = SamplingRun.objects.filter(
                decision_space__brand=brand, status='completed',
                competitor_analyses__brand=brand,
            ).order_by('-created_at').first()
            if fallback_run and fallback_run != target_run:
                analyses = CompetitorAnalysis.objects.filter(
                    sampling_run=fallback_run, brand=brand,
                ).select_related('competitor').order_by('-share_of_voice')

        for a in analyses:
            rows.append([
                a.competitor.name,
                a.competitor.get_competitor_type_display() if hasattr(a.competitor, 'get_competitor_type_display') else a.competitor.competitor_type,
                a.mention_count,
                f"{a.share_of_voice}%",
                f"{a.win_rate}%",
                float(a.competitor_influence_score),
                a.positive_mentions,
                a.neutral_mentions,
                a.negative_mentions,
                a.ranked_above_brand,
                a.ranked_below_brand,
            ])
        return rows, headers

    def _data_sampling_run(self, brand, parameters):
        from app.sampling.models import SamplingRun, SamplingPromptExecution

        headers = [
            'prompt_text', 'prompt_type', 'prompt_role', 'dimension', 'stage',
            'llm_model', 'response_text_preview', 'brand_mentioned',
            'brand_sentiment', 'competitors_mentioned', 'share_of_voice',
        ]
        rows = []

        target_run = self._resolve_run(brand, parameters)
        if target_run:
            runs = [target_run]
        else:
            runs = SamplingRun.objects.filter(decision_space__brand=brand).order_by('-created_at')[:1]

        for run in runs:
            for exe in run.executions.select_related('prompt__dimension__stage').filter(status='completed'):
                prompt = exe.prompt
                dim = prompt.dimension
                stage = dim.stage

                # Get intelligence if available
                brand_mentioned = ''
                brand_sentiment = ''
                competitors = ''
                sov = ''
                try:
                    intel = exe.intelligence
                    # Check brand mentions
                    for bm in intel.mentions.filter(is_target_brand=True):
                        brand_mentioned = 'Yes'
                        brand_sentiment = bm.sentiment
                    if not brand_mentioned:
                        brand_mentioned = 'No'
                    comp_names = intel.mentions.filter(is_target_brand=False).values_list('brand_name', flat=True)
                    competitors = ', '.join(comp_names[:5])
                    sov = json.dumps(intel.share_of_voice) if intel.share_of_voice else ''
                except Exception:
                    pass

                rows.append([
                    prompt.text,
                    prompt.get_prompt_type_display(),
                    prompt.get_prompt_set_role_display(),
                    dim.name,
                    stage.name,
                    exe.model,
                    exe.response_text[:200] if exe.response_text else '',
                    brand_mentioned,
                    brand_sentiment,
                    competitors,
                    sov,
                ])
        return rows, headers

    def _data_influence_scorecard(self, brand, parameters):
        from app.influence.models import InfluenceScore

        headers = ['date', 'overall_score']
        rows = []

        target_run = self._resolve_run(brand, parameters)

        # Scope queries to specific run if provided
        score_filter = {'brand': brand}
        if target_run:
            score_filter['sampling_run'] = target_run

        # Get unique stage names for dynamic columns
        stage_names = list(
            InfluenceScore.objects.filter(
                level='stage', **score_filter
            ).values_list('level_ref_name', flat=True).distinct()
        )
        for s in stage_names:
            headers.append(f"stage_{s}")

        # Get unique dimension names
        dim_names = list(
            InfluenceScore.objects.filter(
                level='dimension', **score_filter
            ).values_list('level_ref_name', flat=True).distinct()
        )
        for d in dim_names:
            headers.append(f"dim_{d}")

        # Group by sampling run
        from app.sampling.models import SamplingRun
        if target_run:
            runs = [target_run]
        else:
            runs = SamplingRun.objects.filter(
                decision_space__brand=brand, status='completed'
            ).order_by('created_at')

        for run in runs:
            overall = InfluenceScore.objects.filter(
                sampling_run=run, brand=brand, level='overall'
            ).first()
            if not overall:
                continue

            row = [
                run.created_at.strftime('%Y-%m-%d'),
                float(overall.normalized_score),
            ]

            stage_scores = {
                s.level_ref_name: float(s.normalized_score)
                for s in InfluenceScore.objects.filter(
                    sampling_run=run, brand=brand, level='stage'
                )
            }
            for s in stage_names:
                row.append(stage_scores.get(s, ''))

            dim_scores = {
                d.level_ref_name: float(d.normalized_score)
                for d in InfluenceScore.objects.filter(
                    sampling_run=run, brand=brand, level='dimension'
                )
            }
            for d in dim_names:
                row.append(dim_scores.get(d, ''))

            rows.append(row)
        return rows, headers

    def _data_vulnerability_report(self, brand, parameters):
        from app.framing.models import DecisionSignal

        headers = [
            'stage', 'dimension', 'prompt_text', 'framing', 'brand_role',
            'omission_flag', 'confidence', 'evidence',
        ]
        rows = []

        target_run = self._resolve_run(brand, parameters)

        # Get negative/risk signals
        signal_filter = {'brand': brand}
        if target_run:
            signal_filter['sampling_run'] = target_run
        signals = DecisionSignal.objects.filter(
            **signal_filter,
        ).filter(
            Q(framing__in=['negative', 'risk_flagged', 'cautious']) | Q(omission_flag=True)
        ).select_related(
            'prompt__dimension__stage'
        ).order_by('-created_at')[:500]

        for sig in signals:
            prompt = sig.prompt
            dim = prompt.dimension
            stage = dim.stage
            evidence = '; '.join(
                span.get('text', '') for span in (sig.evidence_spans or [])
            )
            rows.append([
                stage.name,
                dim.name,
                prompt.text,
                sig.get_framing_display(),
                sig.get_brand_role_display(),
                sig.omission_flag,
                float(sig.confidence_score),
                evidence[:300],
            ])
        return rows, headers

    # ── Comprehensive PDF Report ─────────────────────────────────────

    def generate_comprehensive_pdf(self, brand, parameters=None):
        """Generate a multi-section comprehensive PDF covering the entire brand analysis."""
        parameters = parameters or {}
        report = GeneratedReport.objects.create(
            brand=brand,
            report_type='comprehensive',
            format='pdf',
            title=f"{brand.name} — Shifu AI Report",
            parameters=parameters,
            status='generating',
        )
        try:
            data = self._gather_comprehensive_data(brand, parameters)
            filename = f"{brand.brand_id}_comprehensive_{timezone.now().strftime('%Y%m%d_%H%M%S')}.pdf"
            filepath = os.path.join(self.REPORTS_DIR, filename)
            self._build_comprehensive_pdf(filepath, brand, data)
            file_size = os.path.getsize(filepath)
            report.file_path = filepath
            report.file_size = file_size
            report.status = 'completed'
            report.generated_at = timezone.now()
            report.sampling_run = data.get('latest_run')
            report.save()
            return report
        except Exception as exc:
            logger.exception("Comprehensive PDF generation failed")
            report.status = 'failed'
            report.error_message = str(exc)
            report.save()
            return report

    def _gather_comprehensive_data(self, brand, parameters=None):
        """Collect all data needed for the comprehensive report in one pass."""
        from app.sampling.models import SamplingRun
        from app.analytics.models import RunSummary, CompetitorTrend
        from app.influence.models import InfluenceScore
        from app.framing.models import DecisionSignal, FramingAnalysis
        from app.competitor.models import CompetitorAnalysis
        from app.action.models import ActionPlan
        from app.attribution.models import ContentAudit

        data = {}
        parameters = parameters or {}
        target_run = self._resolve_run(brand, parameters)
        latest_run = target_run or SamplingRun.objects.filter(
            decision_space__brand=brand, status='completed',
        ).order_by('-created_at').first()
        data['latest_run'] = latest_run

        if not latest_run:
            return data

        data['run_summary'] = RunSummary.objects.filter(
            brand=brand, sampling_run=latest_run,
        ).first()

        data['influence_overall'] = InfluenceScore.objects.filter(
            brand=brand, sampling_run=latest_run, level='overall',
        ).first()
        data['influence_stages'] = list(InfluenceScore.objects.filter(
            brand=brand, sampling_run=latest_run, level='stage',
        ).order_by('level_ref_name'))
        data['influence_dimensions'] = list(InfluenceScore.objects.filter(
            brand=brand, sampling_run=latest_run, level='dimension',
        ).order_by('-normalized_score'))

        data['framing_analysis'] = FramingAnalysis.objects.filter(
            brand=brand, sampling_run=latest_run,
        ).first()

        signals_qs = DecisionSignal.objects.filter(brand=brand, sampling_run=latest_run)
        data['signal_counts'] = {
            'total': signals_qs.count(),
            'positive': signals_qs.filter(framing='positive').count(),
            'negative': signals_qs.filter(framing='negative').count(),
            'neutral': signals_qs.filter(framing='neutral').count(),
            'cautious': signals_qs.filter(framing='cautious').count(),
            'risk_flagged': signals_qs.filter(framing='risk_flagged').count(),
            'omission': signals_qs.filter(omission_flag=True).count(),
        }

        # Try latest run first; fall back to most recent run with competitor data
        comp_analyses = list(CompetitorAnalysis.objects.filter(
            brand=brand, sampling_run=latest_run,
        ).select_related('competitor').order_by('-share_of_voice'))
        if not comp_analyses:
            # Find the most recent run that has competitor analyses for this brand
            from app.sampling.models import SamplingRun as _SR
            comp_run = _SR.objects.filter(
                decision_space__brand=brand, status='completed',
                competitor_analyses__brand=brand,
            ).order_by('-created_at').first()
            if comp_run and comp_run != latest_run:
                comp_analyses = list(CompetitorAnalysis.objects.filter(
                    brand=brand, sampling_run=comp_run,
                ).select_related('competitor').order_by('-share_of_voice'))
        data['competitors'] = comp_analyses

        data['competitor_trends'] = list(CompetitorTrend.objects.filter(
            brand=brand, sampling_run=latest_run,
        ))

        data['vulnerabilities'] = list(DecisionSignal.objects.filter(
            brand=brand, sampling_run=latest_run,
        ).filter(
            Q(framing__in=['negative', 'risk_flagged', 'cautious']) | Q(omission_flag=True)
        ).select_related('prompt__dimension__stage').order_by('-confidence_score')[:50])

        action_plan = ActionPlan.objects.filter(
            brand=brand, sampling_run=latest_run,
        ).first()
        data['action_plan'] = action_plan
        data['actions'] = list(
            action_plan.actions.order_by('-priority_score')[:15]
        ) if action_plan else []

        content_audit = ContentAudit.objects.filter(
            brand=brand, sampling_run=latest_run, status='completed',
        ).first()
        data['content_audit'] = content_audit
        data['content_gaps'] = list(
            content_audit.gaps.order_by('-impact_score')[:10]
        ) if content_audit else []

        return data

    def _build_comprehensive_pdf(self, filepath, brand, data):
        """Build the multi-section comprehensive PDF."""
        page_w, page_h = A4
        margin_val = 15 * mm
        avail_width = page_w - 2 * margin_val
        generated_at = timezone.now().strftime('%B %d, %Y')

        NAVY = colors.HexColor('#1e3a5f')
        BRAND_BLUE = colors.HexColor('#2563eb')
        TEXT_BODY = colors.HexColor('#374151')
        TEXT_MUTED = colors.HexColor('#9ca3af')

        def _draw_red_panda(canvas, cx, cy, size):
            """Draw a polished red panda mascot centered at (cx, cy)."""
            s = size
            FUR = colors.HexColor('#E65100')
            FUR_DEEP = colors.HexColor('#BF360C')
            EAR_INNER = colors.HexColor('#6D2C0A')
            FACE = colors.HexColor('#FFF8E1')
            PATCH = colors.HexColor('#3E2723')
            EYE = colors.HexColor('#0D0604')
            MOUTH = colors.HexColor('#5D4037')
            WHITE = colors.white

            # -- Ears --
            canvas.setFillColor(FUR_DEEP)
            canvas.circle(cx - s * 0.35, cy + s * 0.40, s * 0.19, fill=True, stroke=False)
            canvas.circle(cx + s * 0.35, cy + s * 0.40, s * 0.19, fill=True, stroke=False)
            canvas.setFillColor(EAR_INNER)
            canvas.circle(cx - s * 0.35, cy + s * 0.42, s * 0.11, fill=True, stroke=False)
            canvas.circle(cx + s * 0.35, cy + s * 0.42, s * 0.11, fill=True, stroke=False)

            # -- Head --
            canvas.setFillColor(FUR)
            canvas.circle(cx, cy, s * 0.48, fill=True, stroke=False)

            # -- Face (cream shield) --
            canvas.setFillColor(FACE)
            canvas.ellipse(
                cx - s * 0.35, cy - s * 0.38,
                cx + s * 0.35, cy + s * 0.04,
                fill=True, stroke=False,
            )
            # Lower face extension
            canvas.ellipse(
                cx - s * 0.28, cy - s * 0.42,
                cx + s * 0.28, cy - s * 0.06,
                fill=True, stroke=False,
            )

            # -- White brow accents on fur --
            canvas.setStrokeColor(colors.HexColor('#FFF8E1'))
            canvas.setLineWidth(s * 0.035)
            for dx_sign in [-1, 1]:
                p = canvas.beginPath()
                p.moveTo(cx + dx_sign * s * 0.30, cy + s * 0.19)
                p.curveTo(
                    cx + dx_sign * s * 0.22, cy + s * 0.28,
                    cx + dx_sign * s * 0.15, cy + s * 0.26,
                    cx + dx_sign * s * 0.14, cy + s * 0.19,
                )
                canvas.drawPath(p, fill=False, stroke=True)

            # -- Eye patches --
            canvas.setFillColor(PATCH)
            canvas.ellipse(
                cx - s * 0.25, cy - s * 0.04,
                cx - s * 0.05, cy + s * 0.20,
                fill=True, stroke=False,
            )
            canvas.ellipse(
                cx + s * 0.05, cy - s * 0.04,
                cx + s * 0.25, cy + s * 0.20,
                fill=True, stroke=False,
            )

            # -- Eyes --
            canvas.setFillColor(EYE)
            canvas.circle(cx - s * 0.15, cy + s * 0.06, s * 0.09, fill=True, stroke=False)
            canvas.circle(cx + s * 0.15, cy + s * 0.06, s * 0.09, fill=True, stroke=False)
            # Primary highlight
            canvas.setFillColor(WHITE)
            canvas.circle(cx - s * 0.12, cy + s * 0.09, s * 0.038, fill=True, stroke=False)
            canvas.circle(cx + s * 0.18, cy + s * 0.09, s * 0.038, fill=True, stroke=False)
            # Secondary highlight
            canvas.setFillColor(colors.HexColor('#ffffff'))
            canvas.setFillAlpha(0.3)
            canvas.circle(cx - s * 0.17, cy + s * 0.03, s * 0.018, fill=True, stroke=False)
            canvas.circle(cx + s * 0.13, cy + s * 0.03, s * 0.018, fill=True, stroke=False)
            canvas.setFillAlpha(1.0)

            # -- Nose --
            canvas.setFillColor(EYE)
            canvas.ellipse(
                cx - s * 0.055, cy - s * 0.12,
                cx + s * 0.055, cy - s * 0.06,
                fill=True, stroke=False,
            )

            # -- Mouth --
            canvas.setStrokeColor(MOUTH)
            canvas.setLineWidth(s * 0.016)
            p = canvas.beginPath()
            p.moveTo(cx - s * 0.06, cy - s * 0.17)
            p.curveTo(cx - s * 0.03, cy - s * 0.22, cx, cy - s * 0.17, cx, cy - s * 0.17)
            canvas.drawPath(p, fill=False, stroke=True)
            p = canvas.beginPath()
            p.moveTo(cx, cy - s * 0.17)
            p.curveTo(cx, cy - s * 0.17, cx + s * 0.03, cy - s * 0.22, cx + s * 0.06, cy - s * 0.17)
            canvas.drawPath(p, fill=False, stroke=True)

        def on_first_page(canvas, doc):
            """Cover page — navy top half, brand info, red panda mascot."""
            canvas.saveState()
            # Navy top block
            canvas.setFillColor(NAVY)
            canvas.rect(0, page_h * 0.55, page_w, page_h * 0.45, fill=True, stroke=False)
            # Accent stripe
            canvas.setFillColor(BRAND_BLUE)
            canvas.rect(0, page_h * 0.55 - 2 * mm, page_w, 2 * mm, fill=True, stroke=False)

            # Red panda mascot (right side of navy area)
            _draw_red_panda(canvas, page_w - 55 * mm, page_h * 0.55 + 55 * mm, 38 * mm)

            # Shifu AI branding
            canvas.setFillColor(colors.white)
            canvas.setFont('Helvetica-Bold', 36)
            canvas.drawString(margin_val + 5 * mm, page_h * 0.55 + 75 * mm, brand.name)
            canvas.setFont('Helvetica-Bold', 18)
            canvas.drawString(margin_val + 5 * mm, page_h * 0.55 + 55 * mm, 'Shifu AI')
            canvas.setFont('Helvetica', 14)
            canvas.drawString(margin_val + 5 * mm, page_h * 0.55 + 38 * mm, 'Brand Intelligence Report')

            # Below divider — industry & date
            canvas.setFillColor(TEXT_BODY)
            canvas.setFont('Helvetica', 13)
            industry = brand.get_industry_display() if hasattr(brand, 'get_industry_display') else ''
            category = getattr(brand, 'specific_category', '') or ''
            label = f"{industry}  —  {category}" if category else industry
            canvas.drawString(margin_val + 5 * mm, page_h * 0.55 - 25 * mm, label)
            canvas.setFillColor(TEXT_MUTED)
            canvas.setFont('Helvetica', 11)
            canvas.drawString(margin_val + 5 * mm, page_h * 0.55 - 42 * mm, generated_at)

            # Footer
            canvas.setFont('Helvetica', 8)
            canvas.drawCentredString(page_w / 2, 12 * mm, 'Confidential')
            canvas.restoreState()

        def on_later_pages(canvas, doc):
            """Thin navy header bar + page number footer."""
            canvas.saveState()
            canvas.setFillColor(NAVY)
            canvas.rect(0, page_h - 10 * mm, page_w, 10 * mm, fill=True, stroke=False)
            canvas.setFillColor(colors.white)
            canvas.setFont('Helvetica', 7)
            canvas.drawString(margin_val, page_h - 7 * mm, f"{brand.name}  |  Shifu AI Report")
            canvas.drawRightString(page_w - margin_val, page_h - 7 * mm, generated_at)
            canvas.setFillColor(TEXT_MUTED)
            canvas.setFont('Helvetica', 7)
            canvas.drawCentredString(page_w / 2, 8 * mm, f"Page {doc.page}")
            canvas.restoreState()

        styles = getSampleStyleSheet()
        s = {
            'body': ParagraphStyle('CBody', parent=styles['Normal'], fontSize=10,
                                   textColor=TEXT_BODY, leading=14, spaceAfter=6),
            'body_small': ParagraphStyle('CBodySm', parent=styles['Normal'], fontSize=9,
                                         textColor=TEXT_BODY, leading=12, spaceAfter=4),
            'heading': ParagraphStyle('CHead', parent=styles['Heading3'], fontSize=12,
                                      textColor=NAVY, spaceBefore=14, spaceAfter=6),
        }

        elements = []
        # Page 1: Cover (drawn via on_first_page callback)
        elements.append(Spacer(1, 1))
        elements.append(PageBreak())

        if data.get('latest_run'):
            self._section_executive_summary(elements, brand, data, s, avail_width)
            elements.append(PageBreak())
            self._section_influence(elements, brand, data, s, avail_width)
            elements.append(PageBreak())
            self._section_signals(elements, brand, data, s, avail_width)
            elements.append(PageBreak())
            self._section_competitors(elements, brand, data, s, avail_width)
            elements.append(PageBreak())
            self._section_vulnerabilities(elements, brand, data, s, avail_width)
            elements.append(PageBreak())
            self._section_actions(elements, brand, data, s, avail_width)
            if data.get('content_audit'):
                elements.append(PageBreak())
                self._section_content_gaps(elements, brand, data, s, avail_width)
        else:
            elements.append(Paragraph(
                "No completed sampling run found. Run a sampling analysis first to "
                "generate the comprehensive report.",
                s['body'],
            ))

        doc = SimpleDocTemplate(
            filepath, pagesize=A4,
            topMargin=18 * mm, bottomMargin=16 * mm,
            leftMargin=margin_val, rightMargin=margin_val,
        )
        doc.build(elements, onFirstPage=on_first_page, onLaterPages=on_later_pages)

    # ── Comprehensive PDF helpers ────────────────────────────────────

    def _comp_section_header(self, title, w):
        """Navy background bar spanning full width with white title text."""
        p = ParagraphStyle('_SH', fontName='Helvetica-Bold', fontSize=13,
                           textColor=colors.white, leading=16)
        t = Table([[Paragraph(title, p)]], colWidths=[w])
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#1e3a5f')),
            ('LEFTPADDING', (0, 0), (-1, -1), 10),
            ('TOPPADDING', (0, 0), (-1, -1), 10),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 10),
        ]))
        return t

    def _comp_stat_cards(self, stats, w):
        """Stat card row: list of (value, label) in light-blue cells."""
        n = len(stats)
        if not n:
            return Spacer(1, 1)
        cw = w / n
        vs = ParagraphStyle('_SV', fontName='Helvetica-Bold', fontSize=20,
                            textColor=colors.HexColor('#1e3a5f'), alignment=TA_CENTER, leading=24)
        ls = ParagraphStyle('_SL', fontSize=8, textColor=colors.HexColor('#6b7280'),
                            alignment=TA_CENTER, leading=10)
        t = Table(
            [[Paragraph(str(v), vs) for v, _ in stats],
             [Paragraph(str(lbl), ls) for _, lbl in stats]],
            colWidths=[cw] * n,
        )
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#eff6ff')),
            ('TOPPADDING', (0, 0), (-1, 0), 14),
            ('BOTTOMPADDING', (0, -1), (-1, -1), 10),
            ('TOPPADDING', (0, -1), (-1, -1), 2),
            ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
            ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#dbeafe')),
        ]))
        return t

    def _comp_data_table(self, headers, rows, w, col_widths=None):
        """Styled data table with dark header, alternating rows."""
        hs = ParagraphStyle('_TH', fontName='Helvetica-Bold', fontSize=8,
                            textColor=colors.white, leading=10)
        cs = ParagraphStyle('_TD', fontSize=8, textColor=colors.HexColor('#374151'), leading=10)
        n = len(headers)
        if not col_widths:
            col_widths = [w / n] * n
        hdr = [Paragraph(str(h), hs) for h in headers]
        body = [[Paragraph(str(v) if v is not None else '', cs) for v in row] for row in rows]
        t = Table([hdr] + body, colWidths=col_widths, repeatRows=1)
        t.setStyle(TableStyle([
            ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#1e3a5f')),
            ('TOPPADDING', (0, 0), (-1, -1), 5),
            ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
            ('LEFTPADDING', (0, 0), (-1, -1), 6),
            ('RIGHTPADDING', (0, 0), (-1, -1), 6),
            ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#e5e7eb')),
            ('VALIGN', (0, 0), (-1, -1), 'TOP'),
            ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f9fafb')]),
        ]))
        return t

    @staticmethod
    def _fmt_delta(val):
        if val is None:
            return '\u2014'
        v = float(val)
        return f"+{v:.1f}" if v > 0 else f"{v:.1f}" if v < 0 else "0.0"

    @staticmethod
    def _fmt_score(val):
        return f"{float(val):.1f}" if val is not None else '\u2014'

    @staticmethod
    def _fmt_pct(val):
        return f"{float(val):.0f}%" if val is not None else '\u2014'

    @staticmethod
    def _delta_color(val):
        if val is None:
            return '#6b7280'
        v = float(val)
        return '#16a34a' if v > 0 else '#dc2626' if v < 0 else '#6b7280'

    # ── Section: Executive Summary ───────────────────────────────────

    def _section_executive_summary(self, elements, brand, data, s, w):
        elements.append(self._comp_section_header('Executive Summary', w))
        elements.append(Spacer(1, 10))

        summary = data.get('run_summary')
        overall = data.get('influence_overall')
        framing = data.get('framing_analysis')
        ap = data.get('action_plan')
        sc = data.get('signal_counts', {})

        # Key metric cards
        cards = []
        if overall:
            cards.append((self._fmt_score(overall.normalized_score), 'Overall Score'))
            cards.append(((overall.direction or '\u2014').title(), 'Direction'))
        if summary:
            cards.append((str(sc.get('total', 0)), 'Total Signals'))
            cards.append((summary.top_competitor or '\u2014', 'Top Competitor'))
        if not cards:
            cards = [('\u2014', 'No Data')]
        elements.append(self._comp_stat_cards(cards, w))
        elements.append(Spacer(1, 10))

        # Signal distribution
        total = sc.get('total', 0)
        if total:
            dist = [
                (f"{sc.get('positive', 0) / total * 100:.0f}%", 'Positive'),
                (f"{sc.get('negative', 0) / total * 100:.0f}%", 'Negative'),
                (f"{sc.get('cautious', 0) / total * 100:.0f}%", 'Cautious'),
                (f"{sc.get('omission', 0) / total * 100:.0f}%", 'Omissions'),
            ]
            elements.append(Paragraph('Signal Distribution', s['heading']))
            elements.append(self._comp_stat_cards(dist, w))
            elements.append(Spacer(1, 10))

        # Action plan counts
        if ap:
            elements.append(Paragraph('Actions by Priority', s['heading']))
            elements.append(self._comp_stat_cards([
                (str(ap.critical_count), 'Critical'),
                (str(ap.high_count), 'High'),
                (str(ap.medium_count), 'Medium'),
                (str(ap.low_count), 'Low'),
            ], w))
            elements.append(Spacer(1, 8))

        # Narrative from framing analysis
        if framing and framing.executive_summary:
            elements.append(Paragraph('Key Findings', s['heading']))
            elements.append(Paragraph(framing.executive_summary, s['body']))

        if framing and framing.key_insights:
            insights = framing.key_insights if isinstance(framing.key_insights, list) else []
            for insight in insights[:5]:
                elements.append(Paragraph(f"&bull; {insight}", s['body_small']))

        # Strategic overview from action plan
        if ap and ap.executive_brief:
            elements.append(Spacer(1, 6))
            elements.append(Paragraph('Strategic Overview', s['heading']))
            elements.append(Paragraph(ap.executive_brief, s['body']))

    # ── Section: Influence Scorecard ─────────────────────────────────

    def _section_influence(self, elements, brand, data, s, w):
        elements.append(self._comp_section_header('Influence Scorecard', w))
        elements.append(Spacer(1, 10))

        overall = data.get('influence_overall')
        stages = data.get('influence_stages', [])
        dims = data.get('influence_dimensions', [])
        summary = data.get('run_summary')

        if overall:
            dc = self._delta_color(overall.delta)
            elements.append(self._comp_stat_cards([
                (self._fmt_score(overall.normalized_score), 'Overall Score'),
                (f'<font color="{dc}">{self._fmt_delta(overall.delta)}</font>', 'Change'),
                ((overall.direction or '\u2014').title(), 'Trend'),
                (str(overall.signal_count or 0), 'Signals Analyzed'),
            ], w))
            elements.append(Spacer(1, 12))

        if stages:
            elements.append(Paragraph('Scores by Decision Stage', s['heading']))
            rows = []
            for st in stages:
                dc = self._delta_color(st.delta)
                rows.append([
                    st.level_ref_name or '\u2014',
                    self._fmt_score(st.normalized_score),
                    f'<font color="{dc}">{self._fmt_delta(st.delta)}</font>',
                    (st.direction or '\u2014').title(),
                    str(st.signal_count or 0),
                ])
            elements.append(self._comp_data_table(
                ['Stage', 'Score', 'Delta', 'Direction', 'Signals'], rows, w,
            ))
            elements.append(Spacer(1, 12))

        if dims:
            elements.append(Paragraph('Dimension Scores (Top 10)', s['heading']))
            rows = []
            for d in dims[:10]:
                dc = self._delta_color(d.delta)
                rows.append([
                    d.level_ref_name or '\u2014',
                    self._fmt_score(d.normalized_score),
                    f'<font color="{dc}">{self._fmt_delta(d.delta)}</font>',
                    (d.direction or '\u2014').title(),
                ])
            elements.append(self._comp_data_table(
                ['Dimension', 'Score', 'Delta', 'Direction'], rows, w,
            ))

        if summary:
            elements.append(Spacer(1, 10))
            if summary.strongest_dimension:
                elements.append(Paragraph(
                    f"<b>Strongest Dimension:</b> {summary.strongest_dimension}", s['body'],
                ))
            if summary.weakest_dimension:
                elements.append(Paragraph(
                    f"<b>Weakest Dimension:</b> {summary.weakest_dimension}", s['body'],
                ))

    # ── Section: Signal Analysis ─────────────────────────────────────

    def _section_signals(self, elements, brand, data, s, w):
        elements.append(self._comp_section_header('Signal Analysis', w))
        elements.append(Spacer(1, 10))

        sc = data.get('signal_counts', {})
        framing = data.get('framing_analysis')
        total = sc.get('total', 0)

        if total:
            elements.append(Paragraph('Framing Distribution', s['heading']))
            rows = []
            for key, label in [('positive', 'Positive'), ('neutral', 'Neutral'),
                                ('negative', 'Negative'), ('cautious', 'Cautious'),
                                ('risk_flagged', 'Risk Flagged')]:
                cnt = sc.get(key, 0)
                rows.append([label, str(cnt), f"{cnt / total * 100:.1f}%"])
            elements.append(self._comp_data_table(
                ['Framing Type', 'Count', 'Percentage'], rows, w,
            ))
            elements.append(Spacer(1, 8))

            omission_rate = sc.get('omission', 0) / total * 100
            elements.append(Paragraph(
                f"<b>Omission Rate:</b> {omission_rate:.1f}% of responses "
                f"({sc.get('omission', 0)} of {total})",
                s['body'],
            ))
            elements.append(Spacer(1, 10))

        if framing:
            if framing.key_insights:
                insights = framing.key_insights if isinstance(framing.key_insights, list) else []
                if insights:
                    elements.append(Paragraph('Key Insights', s['heading']))
                    for insight in insights:
                        elements.append(Paragraph(f"&bull; {insight}", s['body_small']))
                    elements.append(Spacer(1, 8))

            if framing.risk_areas:
                risks = framing.risk_areas if isinstance(framing.risk_areas, list) else []
                if risks:
                    elements.append(Paragraph('Risk Areas', s['heading']))
                    for risk in risks:
                        elements.append(Paragraph(f"&bull; {risk}", s['body_small']))
                    elements.append(Spacer(1, 8))

            if framing.recommendations:
                recs = framing.recommendations if isinstance(framing.recommendations, list) else []
                if recs:
                    elements.append(Paragraph('Recommendations', s['heading']))
                    for rec in recs:
                        elements.append(Paragraph(f"&bull; {rec}", s['body_small']))

    # ── Section: Competitive Landscape ───────────────────────────────

    def _section_competitors(self, elements, brand, data, s, w):
        elements.append(self._comp_section_header('Competitive Landscape', w))
        elements.append(Spacer(1, 10))

        competitors = data.get('competitors', [])
        trends = data.get('competitor_trends', [])
        summary = data.get('run_summary')

        if not competitors:
            elements.append(Paragraph('No competitor data available for this run.', s['body']))
            return

        if summary and summary.brand_sov is not None:
            elements.append(self._comp_stat_cards([
                (self._fmt_pct(summary.brand_sov), f'{brand.name} SOV'),
                (summary.top_competitor or '\u2014', 'Top Competitor'),
                (self._fmt_pct(summary.top_competitor_sov), 'Top Comp. SOV'),
                (str(summary.competitor_count or 0), 'Competitors'),
            ], w))
            elements.append(Spacer(1, 12))

        elements.append(Paragraph('Competitor Share of Voice', s['heading']))
        rows = []
        for c in competitors[:15]:
            rows.append([
                c.competitor.name,
                self._fmt_pct(c.share_of_voice),
                self._fmt_pct(c.win_rate),
                str(c.mention_count),
                str(c.positive_mentions),
                str(c.neutral_mentions),
                str(c.negative_mentions),
                self._fmt_score(c.competitor_influence_score),
            ])
        col_widths = [w * 0.18, w * 0.10, w * 0.10, w * 0.10,
                      w * 0.10, w * 0.10, w * 0.10, w * 0.12]
        # Remaining 10% for padding tolerance
        elements.append(self._comp_data_table(
            ['Competitor', 'SOV', 'Win Rate', 'Mentions',
             'Positive', 'Neutral', 'Negative', 'Influence'],
            rows, w, col_widths,
        ))

        if trends:
            elements.append(Spacer(1, 12))
            elements.append(Paragraph('Competitor Trends', s['heading']))
            t_rows = []
            for t in trends:
                dc_s = self._delta_color(t.sov_delta)
                dc_w = self._delta_color(t.win_rate_delta)
                dc_i = self._delta_color(t.influence_delta)
                t_rows.append([
                    t.competitor_name,
                    f'<font color="{dc_s}">{self._fmt_delta(t.sov_delta)}</font>',
                    f'<font color="{dc_w}">{self._fmt_delta(t.win_rate_delta)}</font>',
                    f'<font color="{dc_i}">{self._fmt_delta(t.influence_delta)}</font>',
                ])
            elements.append(self._comp_data_table(
                ['Competitor', 'SOV Delta', 'Win Rate Delta', 'Influence Delta'],
                t_rows, w,
            ))

    # ── Section: Vulnerability Assessment ────────────────────────────

    def _section_vulnerabilities(self, elements, brand, data, s, w):
        elements.append(self._comp_section_header('Vulnerability Assessment', w))
        elements.append(Spacer(1, 10))

        vulns = data.get('vulnerabilities', [])
        summary = data.get('run_summary')

        if not vulns:
            elements.append(Paragraph('No vulnerabilities detected in this run.', s['body']))
            return

        if summary:
            elements.append(self._comp_stat_cards([
                (str(summary.vulnerability_count or 0), 'Total Vulnerabilities'),
                (str(summary.critical_vulnerabilities or 0), 'Critical'),
            ], w))
            elements.append(Spacer(1, 12))

        # Group by stage
        by_stage = {}
        for v in vulns:
            stage_name = 'Unknown'
            if v.prompt and v.prompt.dimension and v.prompt.dimension.stage:
                stage_name = v.prompt.dimension.stage.name
            by_stage.setdefault(stage_name, []).append(v)

        for stage_name, stage_vulns in sorted(by_stage.items()):
            elements.append(Paragraph(f'Stage: {stage_name}', s['heading']))
            rows = []
            for v in stage_vulns[:15]:
                dim_name = v.prompt.dimension.name if v.prompt and v.prompt.dimension else '\u2014'
                framing_label = v.get_framing_display() if hasattr(v, 'get_framing_display') else v.framing
                role_label = v.get_brand_role_display() if hasattr(v, 'get_brand_role_display') else v.brand_role
                evidence = ''
                if v.evidence_spans:
                    evidence = '; '.join(
                        span.get('text', '')[:80] for span in (v.evidence_spans or [])[:2]
                    )
                rows.append([
                    dim_name, framing_label, role_label,
                    f"{float(v.confidence_score):.0%}", evidence[:150],
                ])
            col_widths = [w * 0.15, w * 0.12, w * 0.15, w * 0.10, w * 0.48]
            elements.append(self._comp_data_table(
                ['Dimension', 'Framing', 'Role', 'Confidence', 'Evidence'],
                rows, w, col_widths,
            ))
            elements.append(Spacer(1, 8))

        # Severity breakdown
        framing_counts = {}
        for v in vulns:
            f_type = v.framing or 'unknown'
            framing_counts[f_type] = framing_counts.get(f_type, 0) + 1
        elements.append(Paragraph('Severity Breakdown', s['heading']))
        sev_rows = [
            [k.replace('_', ' ').title(), str(c)]
            for k, c in sorted(framing_counts.items(), key=lambda x: -x[1])
        ]
        elements.append(self._comp_data_table(['Type', 'Count'], sev_rows, w * 0.4))

    # ── Section: Action Plan ─────────────────────────────────────────

    def _section_actions(self, elements, brand, data, s, w):
        elements.append(self._comp_section_header('Action Plan', w))
        elements.append(Spacer(1, 10))

        ap = data.get('action_plan')
        actions = data.get('actions', [])

        if not ap:
            elements.append(Paragraph('No action plan generated for this run.', s['body']))
            return

        if ap.executive_brief:
            elements.append(Paragraph(ap.executive_brief, s['body']))
            elements.append(Spacer(1, 10))

        elements.append(self._comp_stat_cards([
            (str(ap.total_actions), 'Total Actions'),
            (str(ap.critical_count), 'Critical'),
            (str(ap.high_count), 'High'),
            (str(ap.medium_count + ap.low_count), 'Medium/Low'),
        ], w))
        elements.append(Spacer(1, 12))

        if actions:
            elements.append(Paragraph('Priority Actions', s['heading']))
            rows = []
            for a in actions:
                rows.append([
                    a.title,
                    a.decision_stage or '\u2014',
                    (a.get_urgency_display() if hasattr(a, 'get_urgency_display') else a.urgency or '\u2014').title(),
                    self._fmt_score(a.impact_score),
                    (a.get_effort_display() if hasattr(a, 'get_effort_display') else a.effort or '\u2014').title(),
                    self._fmt_score(a.priority_score),
                ])
            col_widths = [w * 0.30, w * 0.18, w * 0.13, w * 0.13, w * 0.13, w * 0.13]
            elements.append(self._comp_data_table(
                ['Title', 'Stage', 'Urgency', 'Impact', 'Effort', 'Priority'],
                rows, w, col_widths,
            ))
            elements.append(Spacer(1, 10))

            # Action details
            elements.append(Paragraph('Action Details', s['heading']))
            for a in actions[:10]:
                elements.append(Paragraph(f"<b>{a.title}</b>", s['body']))
                if a.rationale:
                    elements.append(Paragraph(
                        f"<i>Rationale:</i> {a.rationale}", s['body_small'],
                    ))
                if a.expected_impact:
                    elements.append(Paragraph(
                        f"<i>Expected Impact:</i> {a.expected_impact}", s['body_small'],
                    ))
                elements.append(Spacer(1, 6))

    # ── Section: Content Gaps ────────────────────────────────────────

    def _section_content_gaps(self, elements, brand, data, s, w):
        elements.append(self._comp_section_header('Content Gaps', w))
        elements.append(Spacer(1, 10))

        audit = data.get('content_audit')
        gaps = data.get('content_gaps', [])

        if audit:
            elements.append(self._comp_stat_cards([
                (self._fmt_score(audit.brand_web_presence_score), 'Web Presence Score'),
                (str(audit.content_gap_count or 0), 'Gaps Found'),
            ], w))
            elements.append(Spacer(1, 8))
            if audit.executive_summary:
                elements.append(Paragraph(audit.executive_summary, s['body']))
                elements.append(Spacer(1, 10))

        if gaps:
            elements.append(Paragraph('Top Content Gaps', s['heading']))
            rows = []
            for g in gaps:
                rows.append([
                    g.topic or '\u2014',
                    g.stage_name or '\u2014',
                    (g.severity or '\u2014').title(),
                    self._fmt_score(g.impact_score),
                    (g.recommendation or '')[:120],
                ])
            col_widths = [w * 0.20, w * 0.12, w * 0.10, w * 0.10, w * 0.48]
            elements.append(self._comp_data_table(
                ['Topic', 'Stage', 'Severity', 'Impact', 'Recommendation'],
                rows, w, col_widths,
            ))
        else:
            elements.append(Paragraph('No content gaps identified.', s['body']))
