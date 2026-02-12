from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views

app_name = 'influence'

router = DefaultRouter()
router.register(r'scores', views.InfluenceScoreViewSet, basename='influencescore')

urlpatterns = [
    # REST API routes
    path('', include(router.urls)),

    # Custom endpoints
    path('runs/<uuid:run_id>/compute/', views.compute_influence, name='compute_influence'),
    path('runs/<uuid:run_id>/scores/', views.get_run_scores, name='run_scores'),
    path('brands/<str:brand_id>/scores/', views.get_brand_scores, name='brand_scores'),
    path('scores/<uuid:score_id>/drivers/', views.get_score_drivers, name='score_drivers'),
]
