"""
Dashboard views for sampling analytics and data visualization.
"""
from django.shortcuts import render, get_object_or_404
from django.db.models import Count, Sum, Avg, Q
from django.conf import settings

from .models import SamplingRun, SamplingPromptExecution
from app.decisionspace.models import DecisionSpace
from app.brand.models import Brand


def sampling_dashboard(request, brand_id=None, decision_space_id=None, run_id=None):
    """
    Main dashboard view showing sampling analytics and data.
    """
    context = {}
    
    # Get brand if specified
    if brand_id:
        brand = get_object_or_404(Brand, brand_id=brand_id)
        context['brand'] = brand
        
        # Get decision spaces for this brand
        decision_spaces = DecisionSpace.objects.filter(brand=brand, is_active=True)
        context['decision_spaces'] = decision_spaces
        
        # Get all sampling runs for this brand
        sampling_runs = SamplingRun.objects.filter(
            decision_space__brand=brand
        ).order_by('-created_at')[:10]
        context['sampling_runs'] = sampling_runs
        
        # Get decision space if specified
        if decision_space_id:
            decision_space = get_object_or_404(DecisionSpace, id=decision_space_id, brand=brand)
            context['decision_space'] = decision_space
            
            # Get sampling runs for this decision space
            runs = SamplingRun.objects.filter(decision_space=decision_space).order_by('-created_at')
            context['runs'] = runs
            
            # Get run if specified
            if run_id:
                run = get_object_or_404(SamplingRun, id=run_id, decision_space=decision_space)
                context['run'] = run
                
                # Get executions for this run (paginated)
                executions = run.executions.all().select_related(
                    'prompt', 'prompt__dimension', 'prompt__dimension__stage'
                ).order_by('-created_at')
                
                # Pagination
                from django.core.paginator import Paginator
                paginator = Paginator(executions, 50)  # 50 per page
                page_number = request.GET.get('page', 1)
                page_obj = paginator.get_page(page_number)
                
                context['executions'] = page_obj
                context['page_obj'] = page_obj
                
                # Analytics for this run
                context['analytics'] = get_run_analytics(run)
            else:
                # If no run specified, show the latest run
                latest_run = runs.first()
                if latest_run:
                    return sampling_dashboard(request, brand_id, decision_space_id, latest_run.id)
    
    # Global statistics
    context['global_stats'] = get_global_statistics()
    
    return render(request, 'sampling/dashboard.html', context)


def get_run_analytics(run: SamplingRun) -> dict:
    """Get analytics for a specific run."""
    executions = run.executions.filter(status='completed')
    
    # Cost breakdown by tier
    tier_a_execs = executions.filter(tier='A')
    tier_b_execs = executions.filter(tier='B')
    
    tier_a_cost = sum(exec.estimated_cost for exec in tier_a_execs)
    tier_b_cost = sum(exec.estimated_cost for exec in tier_b_execs)
    
    # Response length statistics
    response_lengths = [len(exec.response_text) for exec in executions]
    avg_response_length = sum(response_lengths) / len(response_lengths) if response_lengths else 0
    
    # Token statistics
    avg_tokens = executions.aggregate(avg=Avg('tokens_used'))['avg'] or 0
    total_tokens = sum(exec.tokens_used for exec in executions)
    
    # Stage breakdown
    stage_breakdown = {}
    for exec in executions:
        stage_name = exec.prompt.dimension.stage.name
        if stage_name not in stage_breakdown:
            stage_breakdown[stage_name] = {'count': 0, 'cost': 0, 'tokens': 0}
        stage_breakdown[stage_name]['count'] += 1
        stage_breakdown[stage_name]['cost'] += float(exec.estimated_cost)
        stage_breakdown[stage_name]['tokens'] += exec.tokens_used
    
    return {
        'total_executions': executions.count(),
        'success_rate': run.success_rate,
        'tier_a': {
            'count': tier_a_execs.count(),
            'cost': float(tier_a_cost),
            'percentage': (tier_a_execs.count() / executions.count() * 100) if executions.count() > 0 else 0
        },
        'tier_b': {
            'count': tier_b_execs.count(),
            'cost': float(tier_b_cost),
            'percentage': (tier_b_execs.count() / executions.count() * 100) if executions.count() > 0 else 0
        },
        'cost_breakdown': {
            'total': float(run.estimated_cost),
            'tier_a': float(tier_a_cost),
            'tier_b': float(tier_b_cost),
            'avg_per_prompt': float(run.estimated_cost / run.completed_prompts) if run.completed_prompts > 0 else 0
        },
        'token_stats': {
            'total': total_tokens,
            'avg': int(avg_tokens),
            'avg_per_prompt': int(total_tokens / executions.count()) if executions.count() > 0 else 0
        },
        'response_stats': {
            'avg_length': int(avg_response_length),
            'min_length': min(response_lengths) if response_lengths else 0,
            'max_length': max(response_lengths) if response_lengths else 0
        },
        'stage_breakdown': stage_breakdown
    }


def get_global_statistics() -> dict:
    """Get global statistics across all runs."""
    all_runs = SamplingRun.objects.all()
    all_executions = SamplingPromptExecution.objects.filter(status='completed')
    
    return {
        'total_runs': all_runs.count(),
        'total_executions': all_executions.count(),
        'total_cost': float(sum(run.estimated_cost for run in all_runs)),
        'total_tokens': sum(run.total_tokens for run in all_runs),
        'avg_success_rate': sum(run.success_rate for run in all_runs) / all_runs.count() if all_runs.count() > 0 else 0
    }

