"""
Main URL configuration for the marketing project.
Routes requests to appropriate microservices.
"""
from django.contrib import admin
from django.urls import path, include
from django.conf import settings
from django.conf.urls.static import static
from rest_framework_simplejwt.views import TokenRefreshView

urlpatterns = [
    path('admin/', admin.site.urls),

    # Master dashboard and decision space detail
    path('', include('app.common.urls')),

    # Authentication
    path('api/auth/', include('app.accounts.urls')),
    path('api/auth/token/refresh/', TokenRefreshView.as_view(), name='token-refresh'),

    # Microservice routes
    path('api/brand/', include('app.brand.urls')),
    path('api/decisionspace/', include('app.decisionspace.urls')),
    path('api/sampling/', include('app.sampling.urls')),
    path('api/framing/', include('app.framing.urls')),
    path('api/influence/', include('app.influence.urls')),
    path('api/action/', include('app.action.urls')),
    path('api/competitor/', include('app.competitor.urls')),
    path('api/attribution/', include('app.attribution.urls')),
    path('api/intelligence/', include('app.intelligence.urls')),
    path('api/reports/', include('app.reports.urls')),
    path('api/analytics/', include('app.analytics.urls')),
    path('api/category/', include('app.category.urls')),
]

# Serve media files in development
if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)
    urlpatterns += static(settings.STATIC_URL, document_root=settings.STATIC_ROOT)

