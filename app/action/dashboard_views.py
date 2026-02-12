"""
Dashboard views for the Action Engine.
"""
from django.shortcuts import render, get_object_or_404
from django.conf import settings

from .models import ActionPlan, ActionRecommendation, ActionEvidence
from app.sampling.models import SamplingRun
from app.decisionspace.models import DecisionSpace
from app.brand.models import Brand
from app.influence.models import InfluenceScore


def action_dashboard(request, brand_id=None, decision_space_id=None, run_id=None):
    """
    Action Engine dashboard — shows prioritised actions,
    executive brief, evidence trails, and stage impact.
    """
    context = {
        'settings': settings,
        'brand_id': brand_id,
        'decision_space_id': decision_space_id,
        'run_id': run_id,
        'active_tab': 'action',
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
            decision_space = get_object_or_404(
                DecisionSpace, id=decision_space_id, brand=brand
            )
            context['decision_space'] = decision_space

            # Filter runs - show completed/partial by default, but allow showing all
            show_all = request.GET.get('show_all', 'false').lower() == 'true'
            if show_all:
                runs = SamplingRun.objects.filter(
                    decision_space=decision_space
                ).order_by('-created_at')
            else:
                # Only show completed and partial runs (exclude running/pending)
                runs = SamplingRun.objects.filter(
                    decision_space=decision_space,
                    status__in=['completed', 'partial']
                ).order_by('-created_at')
            context['runs'] = runs
            context['show_all_runs'] = show_all

            if run_id:
                run = get_object_or_404(
                    SamplingRun, id=run_id, decision_space=decision_space
                )
                context['run'] = run

                # Check if action plan exists
                plan = ActionPlan.objects.filter(
                    sampling_run=run, brand=brand
                ).first()
                context['plan'] = plan

                if plan:
                    # Fetch all actions sorted by priority
                    actions = list(
                        ActionRecommendation.objects.filter(
                            action_plan=plan
                        ).order_by('-priority_score')
                    )
                    context['actions'] = actions

                    # Actions by urgency
                    context['critical_actions'] = [a for a in actions if a.urgency == 'critical']
                    context['high_actions'] = [a for a in actions if a.urgency == 'high']
                    context['medium_actions'] = [a for a in actions if a.urgency == 'medium']
                    context['low_actions'] = [a for a in actions if a.urgency == 'low']

                    # Actions by type
                    type_counts = {}
                    for a in actions:
                        t = a.action_type
                        type_counts[t] = type_counts.get(t, 0) + 1
                    context['type_counts'] = type_counts

                    # Stage impact: which stages are most affected
                    stage_impact = {}
                    for a in actions:
                        stage = a.decision_stage
                        if stage not in stage_impact:
                            stage_impact[stage] = {
                                'count': 0,
                                'critical': 0,
                                'high': 0,
                                'actions': [],
                            }
                        stage_impact[stage]['count'] += 1
                        if a.urgency == 'critical':
                            stage_impact[stage]['critical'] += 1
                        elif a.urgency == 'high':
                            stage_impact[stage]['high'] += 1
                        stage_impact[stage]['actions'].append(a)
                    context['stage_impact'] = stage_impact

                    # Evidence for each action (pre-fetch for template)
                    # Build a dict keyed by action ID (as string) for template lookup
                    action_evidence_map = {}
                    for a in actions:
                        evidence = list(
                            ActionEvidence.objects.filter(action=a)
                            .select_related('signal', 'influence_driver')
                            .order_by('-confidence_score')[:10]
                        )
                        action_evidence_map[str(a.id)] = evidence
                    context['action_evidence_map'] = action_evidence_map

                    # Check if influence scores exist
                    overall_score = InfluenceScore.objects.filter(
                        sampling_run=run, brand=brand, level='overall'
                    ).first()
                    context['overall_influence'] = overall_score

                else:
                    # Even without action plan, show available data
                    # Check if influence scores exist
                    overall_score = InfluenceScore.objects.filter(
                        sampling_run=run, brand=brand, level='overall'
                    ).first()
                    context['overall_influence'] = overall_score
                    context['has_influence'] = overall_score is not None
                    
                    # Get stage-level scores
                    stage_scores = InfluenceScore.objects.filter(
                        sampling_run=run, brand=brand, level='stage'
                    ).order_by('level_ref_name')
                    context['stage_scores'] = stage_scores
                    
                    # Get dimension-level scores
                    dimension_scores = InfluenceScore.objects.filter(
                        sampling_run=run, brand=brand, level='dimension'
                    ).select_related().order_by('level_ref_name')
                    context['dimension_scores'] = dimension_scores
                    
                    # Get signal count
                    from app.framing.models import DecisionSignal
                    signal_count = DecisionSignal.objects.filter(
                        sampling_run=run, brand=brand
                    ).count()
                    context['signal_count'] = signal_count
                    
                    # Check if we can generate action plan
                    context['can_generate_plan'] = overall_score is not None

    return render(request, 'action/dashboard.html', context)

