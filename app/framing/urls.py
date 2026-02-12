from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views

app_name = 'framing'

router = DefaultRouter()
router.register(r'signals', views.DecisionSignalViewSet, basename='decisionsignal')

urlpatterns = [
    # REST API routes
    path('', include(router.urls)),

    # Custom endpoints
    path('runs/<uuid:run_id>/classify/', views.classify_sampling_run, name='classify_sampling_run'),
    path('runs/<uuid:run_id>/analysis/', views.get_framing_analysis, name='get_framing_analysis'),
    path('brands/<str:brand_id>/signals/', views.get_brand_signals, name='get_brand_signals'),
    path('runs/<uuid:run_id>/signals/', views.get_run_signals, name='get_run_signals'),
]
