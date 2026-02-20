"""
URL configuration for brand microservice.
"""
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views

app_name = 'brand'

# Create router and register viewsets
router = DefaultRouter()
router.register(r'brands', views.BrandViewSet, basename='brand')

urlpatterns = [
    path('', include(router.urls)),
]


