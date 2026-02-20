"""
Clear all data from the database (except auth users).
This resets the system to a clean state.
"""
import os
import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

from django.db import transaction
from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionStage, DecisionDimension, DecisionPrompt, CompetitorContext
from app.sampling.models import SamplingRun, SamplingPromptExecution
from app.framing.models import DecisionSignal, FramingAnalysis
from app.influence.models import InfluenceScore, InfluenceDriver
from app.action.models import ActionPlan, ActionRecommendation, ActionEvidence
from app.competitor.models import CompetitorAnalysis

print("=" * 80)
print("CLEARING DATABASE")
print("=" * 80)

with transaction.atomic():
    print("\n1. Deleting Competitor Analyses...")
    count = CompetitorAnalysis.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} competitor analyses")
    
    print("\n2. Deleting Action Plans...")
    count = ActionPlan.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} action plans")
    
    print("\n3. Deleting Action Recommendations...")
    count = ActionRecommendation.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} action recommendations")
    
    print("\n4. Deleting Action Evidence...")
    count = ActionEvidence.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} action evidence records")
    
    print("\n5. Deleting Influence Scores...")
    count = InfluenceScore.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} influence scores")
    
    print("\n6. Deleting Influence Drivers...")
    count = InfluenceDriver.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} influence drivers")
    
    print("\n7. Deleting Framing Analyses...")
    count = FramingAnalysis.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} framing analyses")
    
    print("\n8. Deleting Decision Signals...")
    count = DecisionSignal.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} decision signals")
    
    print("\n9. Deleting Sampling Executions...")
    count = SamplingPromptExecution.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} sampling executions")
    
    print("\n10. Deleting Sampling Runs...")
    count = SamplingRun.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} sampling runs")
    
    print("\n11. Deleting Decision Prompts...")
    count = DecisionPrompt.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} decision prompts")
    
    print("\n12. Deleting Decision Dimensions...")
    count = DecisionDimension.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} decision dimensions")
    
    print("\n13. Deleting Decision Stages...")
    count = DecisionStage.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} decision stages")
    
    print("\n14. Deleting Competitor Contexts...")
    count = CompetitorContext.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} competitor contexts")
    
    print("\n15. Deleting Decision Spaces...")
    count = DecisionSpace.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} decision spaces")
    
    print("\n16. Deleting Brands...")
    count = Brand.objects.all().delete()[0]
    print(f"   ✓ Deleted {count} brands")

print("\n" + "=" * 80)
print("DATABASE CLEARED SUCCESSFULLY!")
print("=" * 80)
print("\nNote: Auth users were preserved.")
print("You can now run the onboarding script to start fresh.")


