"""
URL configuration for the Category Intelligence Engine.
"""
from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views
from . import brand_report_views
from .pdf_report import BrandPDFReportView

app_name = 'category'

router = DefaultRouter()
router.register(r'profiles', views.CategoryProfileViewSet, basename='category-profile')
router.register(r'scans', views.CategoryScanViewSet, basename='category-scan')
router.register(r'prompts', views.CategoryPromptViewSet, basename='category-prompt')
router.register(r'conversations', views.ConversationThreadViewSet, basename='category-conversation')
router.register(r'conversation-turns', views.ConversationTurnViewSet, basename='category-conversation-turn')

urlpatterns = [
    path('', include(router.urls)),
    path('compare/', views.ScanComparisonView.as_view(), name='category-scan-compare'),
    path('providers/', views.ProvidersView.as_view(), name='category-providers'),
    # Public dashboard endpoints
    path('dashboard/', views.CategoryDashboardView.as_view(), name='category-dashboard'),
    path('dashboard/<str:category_id>/leaderboard/', views.CategoryLeaderboardView.as_view(), name='category-leaderboard'),
    path('dashboard/citations/', views.CitationLandscapeView.as_view(), name='category-citations'),
    path('dashboard/citations/compare/', views.CitationCompareView.as_view(), name='category-citations-compare'),
    path('dashboard/citations/brands/', views.CitationBrandsView.as_view(), name='category-citations-brands'),
    # Brand Intelligence Report endpoints
    path('dashboard/brands/search/', brand_report_views.BrandSearchView.as_view(), name='brand-search'),
    path('dashboard/brands/compare/', brand_report_views.BrandCompareView.as_view(), name='brand-compare'),
    path('dashboard/brands/<str:brand_name>/report/', brand_report_views.BrandReportView.as_view(), name='brand-report'),
    path('dashboard/brands/<str:brand_name>/report/pdf/', BrandPDFReportView.as_view(), name='brand-report-pdf'),
]
