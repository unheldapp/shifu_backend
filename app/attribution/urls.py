from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views

app_name = 'attribution'

router = DefaultRouter()
router.register(r'audits', views.ContentAuditViewSet, basename='contentaudit')
router.register(r'gaps', views.ContentGapViewSet, basename='contentgap')
router.register(r'briefs', views.ContentBriefViewSet, basename='contentbrief')

urlpatterns = [
    # REST API routes
    path('', include(router.urls)),

    # Custom endpoints
    path('runs/<uuid:run_id>/audit/', views.trigger_content_audit, name='trigger_audit'),
    path('brands/<str:brand_id>/audit/', views.get_brand_content_audit, name='brand_audit'),
    path('runs/<uuid:run_id>/audit/results/', views.get_run_content_audit, name='run_audit'),
    path('gaps/<uuid:gap_id>/', views.get_gap_detail, name='gap_detail'),
    path('signals/<uuid:signal_id>/', views.get_signal_attribution, name='signal_attribution'),
]
