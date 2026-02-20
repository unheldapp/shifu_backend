"""
Fix cost calculations for existing sampling runs.
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.sampling.models import SamplingRun, SamplingPromptExecution
from app.sampling.services import SamplingService
from decimal import Decimal

service = SamplingService()

print("Fixing cost calculations...")
print("=" * 80)

runs = SamplingRun.objects.filter(decision_space__brand__brand_id='janitri')

for run in runs:
    print(f"\nRun: {str(run.id)[:8]}...")
    print(f"  Status: {run.status}")
    print(f"  Old total cost: ${run.estimated_cost:.4f}")
    
    # Recalculate all executions
    executions = run.executions.filter(status='completed')
    new_total = Decimal('0')
    new_tier_a_cost = Decimal('0')
    new_tier_b_cost = Decimal('0')
    
    for exec in executions:
        new_cost = service._calculate_cost(
            exec.tier,
            exec.model,
            exec.prompt_tokens,
            exec.completion_tokens
        )
        exec.estimated_cost = new_cost
        exec.save(update_fields=['estimated_cost'])
        new_total += new_cost
        
        if exec.tier == 'A':
            new_tier_a_cost += new_cost
        else:
            new_tier_b_cost += new_cost
    
    # Update run totals
    run.estimated_cost = new_total
    run.save(update_fields=['estimated_cost'])
    
    print(f"  New total cost: ${new_total:.4f}")
    print(f"  Tier A cost: ${new_tier_a_cost:.4f}")
    print(f"  Tier B cost: ${new_tier_b_cost:.4f}")
    print(f"  Executions updated: {executions.count()}")

print("\n" + "=" * 80)
print("Cost fix complete!")


