"""
AI-powered endpoints for Decision Space operations.
Uses OpenAI for prompt generation and analysis.
"""
from rest_framework.decorators import api_view, permission_classes
from rest_framework.permissions import IsAuthenticatedOrReadOnly, AllowAny
from django.conf import settings
from rest_framework.response import Response
from rest_framework import status
from django.shortcuts import get_object_or_404

from .models import DecisionSpace, DecisionStage, DecisionDimension, DecisionPrompt
from .services import OpenAIService, DecisionSpaceTemplateService


@api_view(['POST'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def apply_template(request, space_id):
    """
    Apply a vertical template to a decision space.
    Creates default stages and dimensions based on the vertical.
    """
    decision_space = get_object_or_404(DecisionSpace, id=space_id)
    
    # Check if space already has stages
    if decision_space.stages.exists():
        return Response(
            {'error': 'Decision space already has stages. Create a new version first.'},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    template_service = DecisionSpaceTemplateService()
    template_service.apply_template(decision_space)
    
    return Response({
        'message': f'Template applied successfully for {decision_space.vertical} vertical',
        'decision_space_id': decision_space.id
    })


@api_view(['POST'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def generate_prompts(request, dimension_id):
    """
    Generate canonical prompts for a dimension using OpenAI.
    
    Body:
        {
            "count": 5  # optional, default 5
        }
    """
    dimension = get_object_or_404(DecisionDimension, id=dimension_id)
    count = request.data.get('count', 5)
    
    ai_service = OpenAIService()
    
    # Determine prompt type distribution based on stage
    stage_name = dimension.stage.name.lower()
    if stage_name in ['awareness']:
        prompt_types = [('generic', count)]  # 100% generic
    elif stage_name in ['consideration']:
        prompt_types = [('generic', int(count * 0.6)), ('brand_aware', int(count * 0.4))]
    elif stage_name in ['comparison']:
        prompt_types = [('brand_aware', int(count * 0.5)), ('brand_specific', int(count * 0.5))]
    else:  # trust/risk, conversion
        prompt_types = [('brand_aware', int(count * 0.3)), ('brand_specific', int(count * 0.7))]
    
    # Get decision space context
    decision_space = dimension.stage.decision_space
    specific_category = decision_space.specific_category or decision_space.brand.specific_category or decision_space.vertical
    target_market = decision_space.target_market or 'B2C'  # Default to B2C if not set
    
    # Generate prompts for each type
    all_prompts = []
    for ptype, pcount in prompt_types:
        if pcount > 0:
            prompts = ai_service.generate_decision_prompts(
                dimension_name=dimension.name,
                stage_name=dimension.stage.name,
                specific_category=specific_category,
                brand_name=decision_space.brand.name,
                count=pcount,
                prompt_type=ptype,
                target_market=target_market
            )
            all_prompts.extend([(pt, ptype) for pt in prompts])
    
    # Create prompt objects
    created_prompts = []
    for prompt_text, prompt_type in all_prompts[:count]:
        prompt = DecisionPrompt.objects.create(
            dimension=dimension,
            text=prompt_text,
            prompt_type=prompt_type,
            confidence_score=0.50,  # AI-generated prompts start at 0.50 (medium)
            source='ai_generated'
        )
        created_prompts.append({
            'id': prompt.id,
            'text': prompt.text,
            'prompt_type': prompt.prompt_type,
            'confidence_score': float(prompt.confidence_score),
            'confidence_level': prompt.confidence_level,
            'source': prompt.source
        })
    
    return Response({
        'message': f'Generated {len(created_prompts)} prompts',
        'prompts': created_prompts
    })


@api_view(['POST'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def generate_stages(request, space_id):
    """
    Generate decision stages using AI based on brand context.
    
    Body:
        {
            "use_ai": true,  # optional, default true
            "target_market": "B2B"  # optional, will use decision space target_market if not provided
        }
    """
    decision_space = get_object_or_404(DecisionSpace, id=space_id)
    
    # Check if space already has stages
    if decision_space.stages.exists():
        return Response(
            {'error': 'Decision space already has stages. Create a new version first.'},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    # Get brand context
    brand = decision_space.brand
    target_market = request.data.get('target_market') or decision_space.target_market or 'B2C'
    specific_category = decision_space.specific_category or brand.specific_category or decision_space.vertical
    
    ai_service = OpenAIService()
    
    # Generate stages using AI
    stages_data = ai_service.generate_decision_stages(
        brand_name=brand.name,
        brand_description=brand.description,
        target_market=target_market,
        specific_category=specific_category,
        industry=brand.industry,
        website=brand.website
    )
    
    if not stages_data:
        return Response(
            {'error': 'Failed to generate stages. Please check API configuration.'},
            status=status.HTTP_500_INTERNAL_SERVER_ERROR
        )
    
    # Create stages and dimensions
    created_stages = []
    for stage_data in stages_data:
        stage = DecisionStage.objects.create(
            decision_space=decision_space,
            name=stage_data['name'],
            order=stage_data['order'],
            description=stage_data.get('description', '')
        )
        
        dimensions = []
        for dim_data in stage_data.get('dimensions', []):
            dimension = DecisionDimension.objects.create(
                stage=stage,
                name=dim_data['name'],
                weight=dim_data.get('weight', 0.25),
                description=dim_data.get('description', '')
            )
            dimensions.append({
                'id': dimension.id,
                'name': dimension.name,
                'weight': float(dimension.weight),
                'description': dimension.description
            })
        
        created_stages.append({
            'id': stage.id,
            'name': stage.name,
            'order': stage.order,
            'description': stage.description,
            'dimensions': dimensions
        })
    
    return Response({
        'message': f'Generated {len(created_stages)} stages',
        'stages': created_stages
    })


@api_view(['POST'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def analyze_prompt(request):
    """
    Analyze prompt relevance to a dimension using AI.
    
    Body:
        {
            "prompt_text": "Is Paytm Flights safe for refunds?",
            "dimension_name": "Refund reliability",
            "stage_name": "Trust / Risk"
        }
    """
    prompt_text = request.data.get('prompt_text')
    dimension_name = request.data.get('dimension_name')
    stage_name = request.data.get('stage_name')
    
    if not all([prompt_text, dimension_name, stage_name]):
        return Response(
            {'error': 'Missing required fields: prompt_text, dimension_name, stage_name'},
            status=status.HTTP_400_BAD_REQUEST
        )
    
    ai_service = OpenAIService()
    analysis = ai_service.analyze_prompt_relevance(
        prompt_text=prompt_text,
        dimension_name=dimension_name,
        stage_name=stage_name
    )
    
    return Response(analysis)


@api_view(['POST'])
@permission_classes([AllowAny] if settings.DEBUG else [IsAuthenticatedOrReadOnly])
def suggest_dimensions(request, stage_id):
    """
    Suggest decision dimensions for a stage using AI.
    
    Body:
        {
            "count": 5  # optional
        }
    """
    from .models import DecisionStage
    stage = get_object_or_404(DecisionStage, id=stage_id)
    
    existing_dimensions = list(stage.dimensions.values_list('name', flat=True))
    
    ai_service = OpenAIService()
    suggestions = ai_service.suggest_dimensions(
        vertical=stage.decision_space.brand.industry,
        stage_name=stage.name,
        existing_dimensions=existing_dimensions
    )
    
    return Response({
        'suggestions': suggestions,
        'stage': {
            'id': stage.id,
            'name': stage.name
        }
    })

