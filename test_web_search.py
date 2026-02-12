"""
Test script to verify web search functionality with OpenAI API.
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
print("TESTING WEB SEARCH FUNCTIONALITY")
print("=" * 80)

# Get or create a test brand
brand, _ = Brand.objects.get_or_create(
    brand_id='test-web-search',
    defaults={
        'name': 'Test Brand for Web Search',
        'slug': 'test-web-search',
        'industry': 'healthcare',
        'specific_category': 'maternal healthcare',
        'target_markets': ['B2C']
    }
)

# Get or create a test decision space
decision_space, _ = DecisionSpace.objects.get_or_create(
    brand=brand,
    target_market='B2C',
    defaults={
        'vertical': 'healthcare',
        'specific_category': 'maternal healthcare',
        'version': 1,
        'is_active': True
    }
)

# Create a test stage and dimension if they don't exist
stage, _ = DecisionStage.objects.get_or_create(
    decision_space=decision_space,
    name='Test Stage',
    defaults={
        'order': 1,
        'description': 'Test stage for web search'
    }
)

dimension, _ = DecisionDimension.objects.get_or_create(
    stage=stage,
    name='Pricing Comparison',
    defaults={
        'weight': Decimal('1.0'),
        'description': 'Test dimension for pricing'
    }
)

# Create test prompts that require current information
test_prompts = [
    "What is the current price of Janitri Innovations' NAVAM baby monitor in 2025?",
    "What are the latest reviews for Janitri Innovations' pregnancy monitoring devices in 2025?",
    "Compare Janitri Innovations' pricing with competitors in the maternal healthcare market in 2025",
]

print(f"\nCreating {len(test_prompts)} test prompts...")
for prompt_text in test_prompts:
    prompt, created = DecisionPrompt.objects.get_or_create(
        dimension=dimension,
        text=prompt_text,
        defaults={
            'prompt_type': 'brand_specific',
            'confidence_score': Decimal('0.50'),
            'source': 'test',
            'is_validated': False
        }
    )
    if created:
        print(f"  ✓ Created: {prompt_text[:60]}...")
    else:
        print(f"  ✓ Already exists: {prompt_text[:60]}...")

# Create a sampling run
print(f"\nCreating sampling run...")
sampling_service = SamplingService()
sampling_run = sampling_service.create_sampling_run(
    decision_space=decision_space,
    run_type='manual',
    metadata={
        'description': 'Test run for web search functionality',
        'test': True
    }
)

print(f"✓ Sampling run created: {sampling_run.id}")
print(f"  Total prompts: {sampling_run.total_prompts}")
print(f"  Tier A: {sampling_run.tier_a_count}")
print(f"  Tier B: {sampling_run.tier_b_count}")

# Execute the sampling run
print(f"\n" + "=" * 80)
print("EXECUTING SAMPLING RUN (this will test web search)")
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
    print(f"Success Rate: {sampling_run.success_rate:.1f}%")
    print(f"Total Tokens: {sampling_run.total_tokens:,}")
    print(f"Estimated Cost: ${sampling_run.estimated_cost:.4f}")
    
    # Show sample responses
    print("\n" + "=" * 80)
    print("SAMPLE RESPONSES")
    print("=" * 80)
    
    executions = sampling_run.executions.filter(status='completed').order_by('created_at')[:3]
    for i, execution in enumerate(executions, 1):
        print(f"\n--- Execution {i} ---")
        print(f"Prompt: {execution.prompt.text}")
        print(f"Tier: {execution.tier}")
        print(f"Model: {execution.model}")
        print(f"Response (first 300 chars): {execution.response_text[:300]}...")
        print(f"Tokens: {execution.tokens_used}")
        print(f"Cost: ${execution.estimated_cost:.6f}")
        
        # Check execution context for tool usage
        if execution.execution_context:
            tool_info = execution.execution_context.get('tools_used', 'Not logged')
            print(f"Tools used: {tool_info}")
    
    print("\n" + "=" * 80)
    print("CHECK THE LOGS ABOVE FOR WEB SEARCH TOOL USAGE MESSAGES")
    print("=" * 80)
    print("\nLook for messages like:")
    print("  - 'Web search enabled for execution...'")
    print("  - 'Model ... used tools: [web_search]'")
    print("  - 'Web search tool executed for execution...'")
    print("\nIf you see 'Web search was enabled but model ... did not use tools',")
    print("it means the model didn't invoke web search (might need different model or API format)")
    
except Exception as e:
    print(f"\n✗ Error during execution: {e}")
    import traceback
    traceback.print_exc()

