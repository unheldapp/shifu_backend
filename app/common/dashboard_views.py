"""
Dashboard views — one focused view per page.

Pages:
    /                                           → master_dashboard
    /brands/<brand_id>/                         → brand_dashboard
    /brands/<brand_id>/spaces/<id>/             → space_dashboard
    /brands/<brand_id>/spaces/<id>/runs/<id>/   → run_dashboard
"""
import json
from django.shortcuts import render, get_object_or_404
from django.db.models import Count, Q

from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionPrompt, DecisionStage, DecisionDimension
from app.sampling.models import SamplingRun
from app.framing.models import DecisionSignal
from app.influence.models import InfluenceScore
from app.action.models import ActionPlan, ActionRecommendation


# ─────────────────────────────────────────────
# Page 1: Master Dashboard
# ─────────────────────────────────────────────
def master_dashboard(request):
    """All brands at a glance."""
    brands = Brand.objects.filter(onboarding_status='active').order_by('-created_at')

    brand_stats = []
    for brand in brands:
        ds_count = DecisionSpace.objects.filter(brand=brand, is_active=True).count()
        latest_run = SamplingRun.objects.filter(
            decision_space__brand=brand
        ).order_by('-created_at').first()

        latest_influence = None
        latest_action_plan = None
        signal_count = 0

        if latest_run:
            latest_influence = InfluenceScore.objects.filter(
                sampling_run=latest_run, brand=brand, level='overall'
            ).first()
            latest_action_plan = ActionPlan.objects.filter(
                sampling_run=latest_run, brand=brand
            ).first()
            signal_count = DecisionSignal.objects.filter(
                sampling_run=latest_run, brand=brand
            ).count()

        brand_stats.append({
            'brand': brand,
            'decision_spaces_count': ds_count,
            'latest_run': latest_run,
            'latest_influence': latest_influence,
            'latest_action_plan': latest_action_plan,
            'signal_count': signal_count,
        })

    context = {
        'brands': brand_stats,
        'total_brands': Brand.objects.filter(onboarding_status='active').count(),
        'total_decision_spaces': DecisionSpace.objects.filter(is_active=True).count(),
        'total_runs': SamplingRun.objects.count(),
        'total_actions': ActionPlan.objects.count(),
    }
    return render(request, 'pages/master.html', context)


# ─────────────────────────────────────────────
# Page 2: Brand Overview
# ─────────────────────────────────────────────
def brand_dashboard(request, brand_id):
    """Brand summary — influence, signals, actions, trend chart."""
    brand = get_object_or_404(Brand, brand_id=brand_id)
    decision_spaces = list(DecisionSpace.objects.filter(brand=brand, is_active=True))

    # Latest run + influence
    latest_run = SamplingRun.objects.filter(
        decision_space__brand=brand
    ).order_by('-created_at').first()

    latest_influence = None
    if latest_run:
        latest_influence = InfluenceScore.objects.filter(
            sampling_run=latest_run, brand=brand, level='overall'
        ).first()

    # Influence trend (last 5 scored runs)
    influence_trend = []
    scored_runs = SamplingRun.objects.filter(
        decision_space__brand=brand,
        status__in=['completed', 'partial'],
    ).order_by('-created_at')[:5]
    for r in scored_runs:
        score = InfluenceScore.objects.filter(
            sampling_run=r, brand=brand, level='overall'
        ).first()
        if score:
            influence_trend.append({
                'date': r.created_at.strftime('%Y-%m-%d'),
                'score': float(score.normalized_score),
            })
    influence_trend.reverse()  # oldest first for chart

    # Stage breakdown from latest scored run
    stage_breakdown = []
    if latest_influence and latest_run:
        for s in InfluenceScore.objects.filter(
            sampling_run=latest_run, brand=brand, level='stage'
        ).order_by('level_ref_name'):
            stage_breakdown.append({
                'name': s.level_ref_name,
                'score': float(s.normalized_score),
            })

    # Signal stats (all time)
    all_signals = DecisionSignal.objects.filter(brand=brand)
    signal_stats = {
        'total': all_signals.count(),
        'positive': all_signals.filter(framing='positive').count(),
        'negative': all_signals.filter(framing='negative').count(),
        'neutral': all_signals.filter(framing='neutral').count(),
        'mentioned': all_signals.filter(brand_mentioned='mentioned').count(),
        'not_mentioned': all_signals.filter(brand_mentioned='not_mentioned').count(),
    }

    # Action stats (all time)
    all_actions = ActionRecommendation.objects.filter(action_plan__brand=brand)
    action_stats = {
        'total': all_actions.count(),
        'critical': all_actions.filter(urgency='critical').count(),
        'high': all_actions.filter(urgency='high').count(),
        'medium': all_actions.filter(urgency='medium').count(),
        'low': all_actions.filter(urgency='low').count(),
    }

    # Recent runs (last 10) with scores
    recent_runs = []
    for r in SamplingRun.objects.filter(
        decision_space__brand=brand
    ).order_by('-created_at')[:10]:
        score_obj = InfluenceScore.objects.filter(
            sampling_run=r, brand=brand, level='overall'
        ).first()
        recent_runs.append({
            'run': r,
            'score': float(score_obj.normalized_score) if score_obj else None,
        })

    # Decision space summary
    space_summary = []
    for ds in decision_spaces:
        ds_run = SamplingRun.objects.filter(decision_space=ds).order_by('-created_at').first()
        ds_influence = None
        if ds_run:
            ds_influence = InfluenceScore.objects.filter(
                sampling_run=ds_run, brand=brand, level='overall'
            ).first()
        space_summary.append({
            'space': ds,
            'run': ds_run,
            'influence': ds_influence,
        })

    # Competitors (from active decision space)
    from app.decisionspace.models import CompetitorContext
    competitors = []
    active_space = brand.active_decision_space
    if active_space:
        for comp in CompetitorContext.objects.filter(decision_space=active_space):
            competitors.append({
                'name': comp.name,
                'type': comp.competitor_type,
                'description': comp.metadata.get('description', '') if comp.metadata else '',
                'overlap_area': comp.metadata.get('overlap_area', '') if comp.metadata else '',
            })

    context = {
        'brand': brand,
        'decision_spaces': decision_spaces,
        'space_summary': space_summary,
        'competitors': competitors,
        'summary': {
            'latest_run': latest_run,
            'latest_influence': latest_influence,
            'influence_trend': influence_trend,
            'influence_trend_json': json.dumps(influence_trend),
            'stage_breakdown': stage_breakdown,
            'signal_stats': signal_stats,
            'action_stats': action_stats,
            'recent_runs': recent_runs,
            'total_runs': SamplingRun.objects.filter(decision_space__brand=brand).count(),
            'total_decision_spaces': len(decision_spaces),
        },
    }
    return render(request, 'pages/brand.html', context)


# ─────────────────────────────────────────────
# Page 3: Decision Space
# ─────────────────────────────────────────────
def space_dashboard(request, brand_id, decision_space_id):
    """Space-level: pipeline controls, prompt stats, runs table."""
    brand = get_object_or_404(Brand, brand_id=brand_id)
    space = get_object_or_404(DecisionSpace, id=decision_space_id, brand=brand)

    # Prompt stats
    prompts = DecisionPrompt.objects.filter(
        dimension__stage__decision_space=space
    )
    prompt_stats = {
        'total': prompts.count(),
        'canonical': prompts.filter(prompt_set_role='canonical').count(),
        'exploratory': prompts.filter(prompt_set_role='exploratory').count(),
        'stress': prompts.filter(prompt_set_role='stress').count(),
    }

    # Runs
    show_all = request.GET.get('show_all', 'false').lower() == 'true'
    if show_all:
        runs_qs = SamplingRun.objects.filter(decision_space=space)
    else:
        runs_qs = SamplingRun.objects.filter(
            decision_space=space, status__in=['completed', 'partial']
        )
    runs_qs = runs_qs.order_by('-created_at')

    runs = []
    for r in runs_qs:
        score_obj = InfluenceScore.objects.filter(
            sampling_run=r, brand=brand, level='overall'
        ).first()
        runs.append({
            'run': r,
            'score': float(score_obj.normalized_score) if score_obj else None,
        })

    total_runs = SamplingRun.objects.filter(decision_space=space).count()

    context = {
        'brand': brand,
        'space': space,
        'prompt_stats': prompt_stats,
        'runs': runs,
        'total_runs': total_runs,
        'show_all': show_all,
    }
    return render(request, 'pages/space.html', context)


# ─────────────────────────────────────────────
# Page 4: Run Analysis
# ─────────────────────────────────────────────
def run_dashboard(request, brand_id, decision_space_id, run_id):
    """Deep-dive into a single run: 5 tabs of data."""
    brand = get_object_or_404(Brand, brand_id=brand_id)
    space = get_object_or_404(DecisionSpace, id=decision_space_id, brand=brand)
    run = get_object_or_404(SamplingRun, id=run_id, decision_space=space)

    # All runs for the switcher dropdown
    all_runs = SamplingRun.objects.filter(
        decision_space=space, status__in=['completed', 'partial']
    ).order_by('-created_at')

    # ── Sampling ──
    executions = run.executions.all().select_related(
        'prompt', 'prompt__dimension', 'prompt__dimension__stage'
    )
    sampling = {
        'total': executions.count(),
        'completed': executions.filter(status='completed').count(),
        'failed': executions.filter(status='failed').count(),
        'pending': executions.filter(status='pending').count(),
        'running': executions.filter(status='running').count(),
        'executions': executions[:50],
    }

    # ── Signals ──
    signals_qs = DecisionSignal.objects.filter(
        sampling_run=run, brand=brand
    ).select_related('prompt', 'prompt__dimension', 'prompt__dimension__stage')

    canonical_signals = signals_qs.filter(prompt__prompt_set_role='canonical')
    exploratory_signals = signals_qs.exclude(prompt__prompt_set_role='canonical')

    framing_breakdown = signals_qs.values('framing').annotate(count=Count('id'))
    mention_breakdown = signals_qs.values('brand_mentioned').annotate(count=Count('id'))
    role_breakdown = signals_qs.values('brand_role').annotate(count=Count('id'))

    signals = {
        'total': signals_qs.count(),
        'canonical_count': canonical_signals.count(),
        'exploratory_count': exploratory_signals.count(),
        'by_framing': {i['framing']: i['count'] for i in framing_breakdown},
        'by_mention': {i['brand_mentioned']: i['count'] for i in mention_breakdown},
        'by_role': {i['brand_role']: i['count'] for i in role_breakdown},
        'sample': signals_qs.order_by('-confidence_score')[:20],
    }

    # ── Influence ──
    overall_score = InfluenceScore.objects.filter(
        sampling_run=run, brand=brand, level='overall'
    ).first()
    stage_scores = InfluenceScore.objects.filter(
        sampling_run=run, brand=brand, level='stage'
    ).order_by('level_ref_name')
    dimension_scores = InfluenceScore.objects.filter(
        sampling_run=run, brand=brand, level='dimension'
    ).order_by('level_ref_name')

    influence = {
        'overall': overall_score,
        'stage_scores': stage_scores,
        'dimension_scores': dimension_scores,
    }

    # ── Actions ──
    plan = ActionPlan.objects.filter(sampling_run=run, brand=brand).first()
    if plan:
        action_items = ActionRecommendation.objects.filter(
            action_plan=plan
        ).order_by('-priority_score')
        actions = {
            'plan': plan,
            'total': action_items.count(),
            'critical': action_items.filter(urgency='critical').count(),
            'high': action_items.filter(urgency='high').count(),
            'medium': action_items.filter(urgency='medium').count(),
            'low': action_items.filter(urgency='low').count(),
            'items': action_items,
            'can_generate': False,
        }
    else:
        actions = {
            'plan': None,
            'can_generate': overall_score is not None,
            'total': 0, 'critical': 0, 'high': 0, 'medium': 0, 'low': 0,
            'items': [],
        }

    context = {
        'brand': brand,
        'space': space,
        'run': run,
        'all_runs': all_runs,
        'sampling': sampling,
        'signals': signals,
        'influence': influence,
        'actions': actions,
    }
    return render(request, 'pages/run.html', context)


# ─────────────────────────────────────────────
# Page 5: Prompts Management
# ─────────────────────────────────────────────
def prompts_dashboard(request, brand_id, decision_space_id):
    """Manage prompts: view, add, edit, delete, import/export CSV."""
    brand = get_object_or_404(Brand, brand_id=brand_id)
    space = get_object_or_404(
        DecisionSpace.objects.prefetch_related(
            'stages__dimensions__prompts'
        ),
        id=decision_space_id, brand=brand,
    )

    total_prompts = 0
    stages_data = []
    for stage in space.stages.all().order_by('order'):
        dims_data = []
        for dim in stage.dimensions.all().order_by('-weight'):
            prompts = list(dim.prompts.all().order_by('prompt_set_role', 'prompt_type'))
            total_prompts += len(prompts)
            dims_data.append({
                'id': dim.id,
                'name': dim.name,
                'weight': dim.weight,
                'prompts': prompts,
            })
        stages_data.append({
            'id': stage.id,
            'name': stage.name,
            'order': stage.order,
            'dimensions': dims_data,
        })

    context = {
        'brand': brand,
        'space': space,
        'stages_data': stages_data,
        'total_prompts': total_prompts,
    }
    return render(request, 'pages/prompts.html', context)
