from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views

app_name = 'action'

router = DefaultRouter()
router.register(r'plans', views.ActionPlanViewSet, basename='actionplan')
router.register(r'recommendations', views.ActionRecommendationViewSet, basename='actionrecommendation')

urlpatterns = [
    # REST API routes
    path('', include(router.urls)),

    # Custom endpoints
    path('runs/<uuid:run_id>/generate/', views.generate_action_plan, name='generate_plan'),
    path('brands/<str:brand_id>/plan/', views.get_brand_action_plan, name='brand_plan'),
    path('runs/<uuid:run_id>/plan/', views.get_run_action_plan, name='run_plan'),
    path('actions/<uuid:action_id>/', views.get_action_detail, name='action_detail'),
    path('actions/<uuid:action_id>/status/', views.update_action_status, name='action_status'),
]
