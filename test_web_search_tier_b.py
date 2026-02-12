"""
Test script to verify web search functionality with Tier B models.
"""
import os
import django
import logging

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()

# Configure logging to see tool usage
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s'
)

from app.brand.models import Brand
from app.decisionspace.models import DecisionSpace, DecisionStage, DecisionDimension, DecisionPrompt
from app.sampling.models import SamplingRun, SamplingPromptExecution
from app.sampling.services import SamplingService
from decimal import Decimal

print("=" * 80)
print("TESTING WEB SEARCH WITH TIER B MODELS")
print("=" * 80)

# Get the test brand and decision space
brand = Brand.objects.get(brand_id='test-web-search')
decision_space = DecisionSpace.objects.filter(brand=brand, target_market='B2C').first()

# Get the dimension
dimension = DecisionDimension.objects.filter(stage__decision_space=decision_space).first()

# Create a single test prompt that requires current information
test_prompt_text = "What is the current price of Janitri Innovations' NAVAM baby monitor in 2025?"

print(f"\nCreating test prompt...")
prompt, _ = DecisionPrompt.objects.get_or_create(
    dimension=dimension,
    text=test_prompt_text,
    defaults={
        'prompt_type': 'brand_specific',
        'confidence_score': Decimal('0.50'),
        'source': 'test',
        'is_validated': False
    }
)

# Create a sampling run
print(f"\nCreating sampling run...")
sampling_service = SamplingService()
sampling_run = sampling_service.create_sampling_run(
    decision_space=decision_space,
    run_type='manual',
    metadata={
        'description': 'Test run for web search with Tier B',
        'test': True
    }
)

# Force all executions to Tier B to test web search
print(f"\nForcing all executions to Tier B...")
for execution in sampling_run.executions.all():
    execution.tier = 'B'
    execution.model = 'gpt-4o'  # Use Tier B model
    execution.save()

print(f"✓ Sampling run created: {sampling_run.id}")
print(f"  Total prompts: {sampling_run.total_prompts}")
print(f"  All executions set to Tier B (gpt-4o)")

# Execute the sampling run
print(f"\n" + "=" * 80)
print("EXECUTING SAMPLING RUN (Tier B with web search)")
print("=" * 80)
print("Watch for log messages about web search tool usage...\n")

try:
    sampling_run = sampling_service.execute_sampling_run(sampling_run)
    
    print("\n" + "=" * 80)
    print("EXECUTION RESULTS")
    print("=" * 80)
    print(f"Status: {sampling_run.status}")
    print(f"Completed: {sampling_run.completed_prompts}/{sampling_run.total_prompts}")
    print(f"Failed: {sampling_run.failed_prompts}")
    
    # Show the response
    execution = sampling_run.executions.filter(status='completed').first()
    if execution:
        print("\n" + "=" * 80)
        print("RESPONSE WITH WEB SEARCH")
        print("=" * 80)
        print(f"Prompt: {execution.prompt.text}")
        print(f"Tier: {execution.tier}")
        print(f"Model: {execution.model}")
        print(f"\nFull Response:\n{execution.response_text}")
        print(f"\nTokens: {execution.tokens_used}")
        print(f"Cost: ${execution.estimated_cost:.6f}")
    
    print("\n" + "=" * 80)
    print("CHECK THE LOGS ABOVE FOR WEB SEARCH TOOL USAGE")
    print("=" * 80)
    
except Exception as e:
    print(f"\n✗ Error during execution: {e}")
    import traceback
    traceback.print_exc()

