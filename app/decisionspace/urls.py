"""
URL configuration for decisionspace microservice.
"""
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views, ai_views

app_name = 'decisionspace'

# Create router and register viewsets
router = DefaultRouter()
router.register(r'spaces', views.DecisionSpaceViewSet, basename='decisionspace')
router.register(r'stages', views.DecisionStageViewSet, basename='decisionstage')
router.register(r'dimensions', views.DecisionDimensionViewSet, basename='decisiondimension')
router.register(r'prompts', views.DecisionPromptViewSet, basename='decisionprompt')
router.register(r'competitors', views.CompetitorContextViewSet, basename='competitorcontext')

urlpatterns = [
    path('health/', views.health_check, name='health_check'),
    
    # AI-powered endpoints
    path('spaces/<uuid:space_id>/apply-template/', ai_views.apply_template, name='apply_template'),
    path('spaces/<uuid:space_id>/generate-stages/', ai_views.generate_stages, name='generate_stages'),
    path('dimensions/<uuid:dimension_id>/generate-prompts/', ai_views.generate_prompts, name='generate_prompts'),
    path('prompts/analyze/', ai_views.analyze_prompt, name='analyze_prompt'),
    path('stages/<uuid:stage_id>/suggest-dimensions/', ai_views.suggest_dimensions, name='suggest_dimensions'),
    
    # REST API routes
    path('', include(router.urls)),
]

