#!/usr/bin/env python
"""
Clean up all Janitri data: signals, sampling runs, prompts, dimensions, stages, decision spaces.
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from app.framing.models import DecisionSignal
from app.sampling.models import SamplingRun, SamplingPromptExecution
from app.decisionspace.models import DecisionSpace, DecisionStage, DecisionDimension, DecisionPrompt
from app.brand.models import Brand

def cleanup_janitri_all():
    print("=" * 80)
    print("CLEANING UP ALL JANITRI DATA")
    print("=" * 80)

    try:
        brand = Brand.objects.get(brand_id='janitri')
        print(f"\n✓ Found brand: {brand.name}")
    except Brand.DoesNotExist:
        print("Error: Janitri brand not found.")
        return

    # Delete signals
    signals_count = DecisionSignal.objects.filter(brand=brand).count()
    DecisionSignal.objects.filter(brand=brand).delete()
    print(f"✓ Deleted {signals_count} decision signals")

    # Delete sampling executions
    executions_count = SamplingPromptExecution.objects.filter(sampling_run__decision_space__brand=brand).count()
    SamplingPromptExecution.objects.filter(sampling_run__decision_space__brand=brand).delete()
    print(f"✓ Deleted {executions_count} sampling executions")

    # Delete sampling runs
    runs_count = SamplingRun.objects.filter(decision_space__brand=brand).count()
    SamplingRun.objects.filter(decision_space__brand=brand).delete()
    print(f"✓ Deleted {runs_count} sampling runs")

    # Delete prompts
    prompts_count = DecisionPrompt.objects.filter(dimension__stage__decision_space__brand=brand).count()
    DecisionPrompt.objects.filter(dimension__stage__decision_space__brand=brand).delete()
    print(f"✓ Deleted {prompts_count} prompts")

    # Delete dimensions
    dimensions_count = DecisionDimension.objects.filter(stage__decision_space__brand=brand).count()
    DecisionDimension.objects.filter(stage__decision_space__brand=brand).delete()
    print(f"✓ Deleted {dimensions_count} dimensions")

    # Delete stages
    stages_count = DecisionStage.objects.filter(decision_space__brand=brand).count()
    DecisionStage.objects.filter(decision_space__brand=brand).delete()
    print(f"✓ Deleted {stages_count} stages")

    # Delete decision spaces
    spaces_count = DecisionSpace.objects.filter(brand=brand).count()
    DecisionSpace.objects.filter(brand=brand).delete()
    print(f"✓ Deleted {spaces_count} decision spaces")

    print("\n" + "=" * 80)
    print("✅ All Janitri data cleaned up!")
    print("=" * 80)

if __name__ == '__main__':
    cleanup_janitri_all()


