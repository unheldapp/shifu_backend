"""
URL configuration for competitor analysis.
"""
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views

app_name = 'competitor'

router = DefaultRouter()
router.register(r'analyses', views.CompetitorAnalysisViewSet, basename='competitoranalysis')

urlpatterns = [
    # REST API routes
    path('', include(router.urls)),
]


