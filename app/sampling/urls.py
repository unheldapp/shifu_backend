"""
URL configuration for sampling microservice.
"""
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views

app_name = 'sampling'

# Create router and register viewsets
router = DefaultRouter()
router.register(r'runs', views.SamplingRunViewSet, basename='sampling-run')
router.register(r'executions', views.SamplingPromptExecutionViewSet, basename='sampling-execution')

urlpatterns = [
    path('', include(router.urls)),
]
