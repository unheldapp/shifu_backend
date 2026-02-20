"""
Dashboard views for the Influence Modeling Engine.
"""
from django.shortcuts import render, get_object_or_404
from django.conf import settings

from .models import InfluenceScore, InfluenceDriver
from app.sampling.models import SamplingRun
from app.decisionspace.models import DecisionSpace
from app.brand.models import Brand


def influence_dashboard(request, brand_id=None, decision_space_id=None, run_id=None):
    """
    Influence dashboard — shows hierarchical influence scores,
    trend indicators, and top drivers.
    """
    context = {
        'settings': settings,
        'brand_id': brand_id,
        'decision_space_id': decision_space_id,
        'run_id': run_id,
        'active_tab': 'influence',
    }

    if brand_id:
        brand = get_object_or_404(Brand, brand_id=brand_id)
        context['brand'] = brand

        decision_spaces = DecisionSpace.objects.filter(brand=brand, is_active=True)
        context['decision_spaces'] = decision_spaces

        sampling_runs = SamplingRun.objects.filter(
            decision_space__brand=brand,
        ).order_by('-created_at')[:10]
        context['sampling_runs'] = sampling_runs

        if decision_space_id:
            decision_space = get_object_or_404(DecisionSpace, id=decision_space_id, brand=brand)
            context['decision_space'] = decision_space

            runs = SamplingRun.objects.filter(decision_space=decision_space).order_by('-created_at')
            context['runs'] = runs

            if run_id:
                run = get_object_or_404(SamplingRun, id=run_id, decision_space=decision_space)
                context['run'] = run

                # Check if influence scores exist for this run
                has_scores = InfluenceScore.objects.filter(
                    sampling_run=run, brand=brand
                ).exists()
                context['has_scores'] = has_scores

                if has_scores:
                    # ── Overall score ──
                    overall = InfluenceScore.objects.filter(
                        sampling_run=run, brand=brand, level='overall'
                    ).first()
                    context['overall'] = overall

                    # ── Stage scores ──
                    stage_scores = list(
                        InfluenceScore.objects.filter(
                            sampling_run=run, brand=brand, level='stage'
                        ).order_by('-normalized_score')
                    )
                    context['stage_scores'] = stage_scores

                    # ── Dimension scores ──
                    dimension_scores = list(
                        InfluenceScore.objects.filter(
                            sampling_run=run, brand=brand, level='dimension'
                        ).order_by('-normalized_score')
                    )
                    context['dimension_scores'] = dimension_scores

                    # Group dimensions by their parent stage
                    dims_by_stage = {}
                    for ds in dimension_scores:
                        parent = ds.parent_ref_id
                        if parent not in dims_by_stage:
                            # Find the stage name
                            stage_obj = next(
                                (s for s in stage_scores if s.level_ref_id == parent), None
                            )
                            dims_by_stage[parent] = {
                                'stage_name': stage_obj.level_ref_name if stage_obj else 'Unknown',
                                'stage_score': stage_obj,
                                'dimensions': [],
                            }
                        dims_by_stage[parent]['dimensions'].append(ds)
                    context['dims_by_stage'] = dims_by_stage

                    # ── Top positive drivers ──
                    top_positive = list(
                        InfluenceDriver.objects.filter(
                            influence_score__sampling_run=run,
                            influence_score__brand=brand,
                            influence_score__level='dimension',
                            weighted_contribution__gt=0,
                        ).order_by('-weighted_contribution')[:10]
                    )
                    context['top_positive'] = top_positive

                    # ── Top negative drivers ──
                    top_negative = list(
                        InfluenceDriver.objects.filter(
                            influence_score__sampling_run=run,
                            influence_score__brand=brand,
                            influence_score__level='dimension',
                            weighted_contribution__lt=0,
                        ).order_by('weighted_contribution')[:10]
                    )
                    context['top_negative'] = top_negative

                    # ── Prompt-level scores (full breakdown) ──
                    prompt_scores = list(
                        InfluenceScore.objects.filter(
                            sampling_run=run, brand=brand, level='prompt'
                        ).order_by('-normalized_score')
                    )
                    context['prompt_scores'] = prompt_scores

    return render(request, 'influence/dashboard.html', context)


