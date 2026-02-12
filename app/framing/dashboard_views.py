"""
Dashboard views for framing detection analytics, AI analysis, and signal visualization.
"""
from django.shortcuts import render, get_object_or_404
from django.db.models import Count, Avg, Q
from django.core.paginator import Paginator, EmptyPage, PageNotAnInteger
from django.conf import settings

from .models import DecisionSignal, FramingAnalysis
from app.sampling.models import SamplingRun
from app.decisionspace.models import DecisionSpace
from app.brand.models import Brand


def framing_dashboard(request, brand_id=None, decision_space_id=None, run_id=None):
    """
    Main dashboard view showing framing detection analytics, AI insights, and signals.
    """
    context = {
        'settings': settings,
        'brand_id': brand_id,
        'decision_space_id': decision_space_id,
        'run_id': run_id,
        'active_tab': 'framing',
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

                # ── AI Analysis (Phase 2) ──
                try:
                    analysis = FramingAnalysis.objects.get(sampling_run=run, brand=brand)
                    context['analysis'] = analysis
                except FramingAnalysis.DoesNotExist:
                    context['analysis'] = None

                # ── Signals queryset ──
                signals_queryset = DecisionSignal.objects.filter(
                    sampling_run=run,
                    brand=brand,
                ).select_related(
                    'prompt', 'prompt__dimension', 'prompt__dimension__stage',
                    'sampling_execution',
                ).order_by('-confidence_score')

                # ── Filters ──
                filter_framing = request.GET.get('framing')
                filter_brand_mentioned = request.GET.get('brand_mentioned')
                filter_omission = request.GET.get('omission_flag')
                filter_stage = request.GET.get('stage')
                search_query = request.GET.get('search')

                if filter_framing:
                    signals_queryset = signals_queryset.filter(framing=filter_framing)
                if filter_brand_mentioned:
                    signals_queryset = signals_queryset.filter(brand_mentioned=filter_brand_mentioned)
                if filter_omission:
                    signals_queryset = signals_queryset.filter(omission_flag=filter_omission.lower() == 'true')
                if filter_stage:
                    signals_queryset = signals_queryset.filter(prompt__dimension__stage__name=filter_stage)
                if search_query:
                    signals_queryset = signals_queryset.filter(
                        Q(prompt__text__icontains=search_query)
                        | Q(sampling_execution__response_text__icontains=search_query)
                    )

                # ── Pagination ──
                paginator = Paginator(signals_queryset, 50)
                page = request.GET.get('page')
                try:
                    signals = paginator.page(page)
                except PageNotAnInteger:
                    signals = paginator.page(1)
                except EmptyPage:
                    signals = paginator.page(paginator.num_pages)

                context['signals'] = signals
                context['current_page'] = signals.number
                context['num_pages'] = paginator.num_pages

                # ── Analytics ──
                context['analytics'] = get_signal_analytics(run, brand)

                # ── Filter values (for form state) ──
                context['filter_framing'] = filter_framing
                context['filter_brand_mentioned'] = filter_brand_mentioned
                context['filter_omission'] = filter_omission
                context['filter_stage'] = filter_stage
                context['search_query'] = search_query

                context['unique_framings'] = (
                    DecisionSignal.objects.filter(sampling_run=run, brand=brand)
                    .values_list('framing', flat=True)
                    .distinct()
                    .order_by('framing')
                )
                context['unique_brand_mentioned'] = (
                    DecisionSignal.objects.filter(sampling_run=run, brand=brand)
                    .values_list('brand_mentioned', flat=True)
                    .distinct()
                    .order_by('brand_mentioned')
                )
                context['unique_stages'] = (
                    DecisionSignal.objects.filter(sampling_run=run, brand=brand)
                    .values_list('prompt__dimension__stage__name', flat=True)
                    .distinct()
                    .order_by('prompt__dimension__stage__name')
                )

    return render(request, 'framing/dashboard.html', context)


def get_signal_analytics(run: SamplingRun, brand: Brand) -> dict:
    """Compute analytics for signals in a run."""
    signals = DecisionSignal.objects.filter(sampling_run=run, brand=brand)
    total = signals.count()
    if total == 0:
        return {'total_signals': 0}

    # Framing breakdown
    framing_counts = signals.values('framing').annotate(count=Count('id'))
    framing_breakdown = {item['framing']: item['count'] for item in framing_counts}

    # Brand mention breakdown
    mention_counts = signals.values('brand_mentioned').annotate(count=Count('id'))
    mention_breakdown = {item['brand_mentioned']: item['count'] for item in mention_counts}

    # Brand role breakdown
    role_counts = signals.values('brand_role').annotate(count=Count('id'))
    role_breakdown = {item['brand_role']: item['count'] for item in role_counts}

    # Comparative position
    position_counts = signals.values('comparative_position').annotate(count=Count('id'))
    position_breakdown = {item['comparative_position']: item['count'] for item in position_counts}

    # Omissions
    omission_count = signals.filter(omission_flag=True).count()

    # Confidence
    avg_confidence = signals.aggregate(avg=Avg('confidence_score'))['avg'] or 0

    # Tier
    tier_counts = signals.values('classification_tier').annotate(count=Count('id'))
    tier_breakdown = {item['classification_tier']: item['count'] for item in tier_counts}

    # Mentioned count (for quick stat card)
    mentioned_count = signals.filter(brand_mentioned='mentioned').count()

    # Stage breakdown (rich)
    stage_breakdown = {}
    for signal in signals.select_related('prompt__dimension__stage'):
        sn = signal.prompt.dimension.stage.name
        if sn not in stage_breakdown:
            stage_breakdown[sn] = {
                'total': 0,
                'positive': 0,
                'negative': 0,
                'neutral': 0,
                'cautious': 0,
                'risk_flagged': 0,
                'mentioned': 0,
                'not_mentioned': 0,
                'implicitly_referenced': 0,
                'omission': 0,
            }
        stage_breakdown[sn]['total'] += 1
        stage_breakdown[sn][signal.framing] = stage_breakdown[sn].get(signal.framing, 0) + 1
        stage_breakdown[sn][signal.brand_mentioned] = stage_breakdown[sn].get(signal.brand_mentioned, 0) + 1
        if signal.omission_flag:
            stage_breakdown[sn]['omission'] += 1

    # Prompt type breakdown
    prompt_type_breakdown = {}
    for signal in signals.select_related('prompt'):
        pt = signal.prompt.prompt_type
        if pt not in prompt_type_breakdown:
            prompt_type_breakdown[pt] = {'total': 0, 'mentioned': 0, 'not_mentioned': 0}
        prompt_type_breakdown[pt]['total'] += 1
        if signal.brand_mentioned == 'mentioned':
            prompt_type_breakdown[pt]['mentioned'] += 1
        elif signal.brand_mentioned == 'not_mentioned':
            prompt_type_breakdown[pt]['not_mentioned'] += 1

    return {
        'total_signals': total,
        'framing_breakdown': framing_breakdown,
        'mention_breakdown': mention_breakdown,
        'role_breakdown': role_breakdown,
        'position_breakdown': position_breakdown,
        'omission_count': omission_count,
        'omission_percentage': (omission_count / total * 100) if total > 0 else 0,
        'avg_confidence': float(avg_confidence),
        'tier_breakdown': tier_breakdown,
        'stage_breakdown': stage_breakdown,
        'prompt_type_breakdown': prompt_type_breakdown,
        'mentioned_count': mentioned_count,
    }
