"""
URL configuration for dashboard pages.

/                                           → master_dashboard
/brands/<brand_id>/                         → brand_dashboard
/brands/<brand_id>/spaces/<id>/             → space_dashboard
/brands/<brand_id>/spaces/<id>/runs/<id>/   → run_dashboard
"""
from django.urls import path
from . import dashboard_views

app_name = 'common'

urlpatterns = [
    path('', dashboard_views.master_dashboard, name='master_dashboard'),
    path('brands/<str:brand_id>/', dashboard_views.brand_dashboard, name='brand_dashboard'),
    path('brands/<str:brand_id>/spaces/<int:decision_space_id>/', dashboard_views.space_dashboard, name='space_dashboard'),
    path('brands/<str:brand_id>/spaces/<int:decision_space_id>/runs/<str:run_id>/', dashboard_views.run_dashboard, name='run_dashboard'),
    path('brands/<str:brand_id>/spaces/<int:decision_space_id>/prompts/', dashboard_views.prompts_dashboard, name='prompts_dashboard'),
]
