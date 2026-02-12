import csv
import json  # noqa: F811
import os
import logging
from io import StringIO
from django.conf import settings
from django.utils import timezone
from django.db.models import Count, Avg, Q

from .models import GeneratedReport

logger = logging.getLogger(__name__)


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
            filename = f"{brand.slug}_{report_type}_{timezone.now().strftime('%Y%m%d_%H%M%S')}.csv"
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

            filename = f"{brand.slug}_{report_type}_{timezone.now().strftime('%Y%m%d_%H%M%S')}.json"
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
            status='failed',
            error_message='PDF generation requires weasyprint or reportlab. Install to enable.',
        )
        return report

    # ── Data extraction per report type ──────────────────────────────

    def _get_report_data(self, brand, report_type, parameters):
        method = getattr(self, f'_data_{report_type}', None)
        if not method:
            raise ValueError(f"Unknown report type: {report_type}")
        return method(brand, parameters)

    def _data_brand_overview(self, brand, parameters):
        from app.decisionspace.models import DecisionSpace, DecisionPrompt
        from app.influence.models import InfluenceScore

        headers = [
            'brand_name', 'industry', 'category', 'target_market',
            'decision_space', 'stage', 'dimension', 'prompt_count',
            'influence_score', 'last_run_date',
        ]
        rows = []
        for ds in DecisionSpace.objects.filter(brand=brand, is_active=True):
            # Get latest overall influence score for this DS
            latest_influence = InfluenceScore.objects.filter(
                brand=brand, decision_space=ds, level='overall'
            ).order_by('-created_at').first()

            last_run = ds.sampling_runs.order_by('-created_at').first()

            for stage in ds.stages.all().order_by('order'):
                for dim in stage.dimensions.all():
                    prompt_count = dim.prompts.count()
                    rows.append([
                        brand.name,
                        brand.get_industry_display(),
                        brand.specific_category,
                        ds.target_market,
                        f"{ds.brand_name} v{ds.version}",
                        stage.name,
                        dim.name,
                        prompt_count,
                        float(latest_influence.normalized_score) if latest_influence else '',
                        last_run.created_at.isoformat() if last_run else '',
                    ])
        return rows, headers

    def _data_competitive_intelligence(self, brand, parameters):
        from app.intelligence.models import BrandMention

        headers = [
            'competitor_name', 'mention_count', 'avg_share_of_voice',
            'avg_sentiment_positive', 'avg_sentiment_negative',
            'top_features', 'recommendation_rate', 'omission_rate',
        ]
        rows = []

        # Get all brand mentions from executions linked to this brand's sampling runs
        from app.sampling.models import SamplingRun
        run_ids = SamplingRun.objects.filter(
            decision_space__brand=brand
        ).values_list('id', flat=True)

        mentions = BrandMention.objects.filter(
            response_intelligence__sampling_execution__sampling_run_id__in=run_ids,
            is_target_brand=False,
        ).values('brand_name').annotate(
            total_mentions=Count('id'),
            avg_positive=Avg('sentiment_scores__positive'),
            avg_negative=Avg('sentiment_scores__negative'),
        )

        for m in mentions:
            # Get detailed data
            brand_mentions = BrandMention.objects.filter(
                response_intelligence__sampling_execution__sampling_run_id__in=run_ids,
                brand_name=m['brand_name'],
                is_target_brand=False,
            )
            total = brand_mentions.count()
            recommended = brand_mentions.filter(role='recommended').count()
            recommendation_rate = (recommended / total * 100) if total else 0

            # Collect features
            all_features = []
            for bm in brand_mentions[:50]:
                all_features.extend(bm.features_attributed or [])
            top_features = ', '.join(list(set(all_features))[:5])

            rows.append([
                m['brand_name'],
                m['total_mentions'],
                '',  # avg_share_of_voice - would need ResponseIntelligence aggregation
                m.get('avg_positive', ''),
                m.get('avg_negative', ''),
                top_features,
                f"{recommendation_rate:.1f}%",
                '',  # omission_rate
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

        run_id = parameters.get('sampling_run_id')
        if run_id:
            runs = SamplingRun.objects.filter(id=run_id, decision_space__brand=brand)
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

        # Get all overall scores over time
        overall_scores = InfluenceScore.objects.filter(
            brand=brand, level='overall'
        ).order_by('created_at')

        # Get unique stage names for dynamic columns
        stage_names = list(
            InfluenceScore.objects.filter(
                brand=brand, level='stage'
            ).values_list('level_ref_name', flat=True).distinct()
        )
        for s in stage_names:
            headers.append(f"stage_{s}")

        # Get unique dimension names
        dim_names = list(
            InfluenceScore.objects.filter(
                brand=brand, level='dimension'
            ).values_list('level_ref_name', flat=True).distinct()
        )
        for d in dim_names:
            headers.append(f"dim_{d}")

        # Group by sampling run
        from app.sampling.models import SamplingRun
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

        # Get negative/risk signals
        signals = DecisionSignal.objects.filter(
            brand=brand,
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
