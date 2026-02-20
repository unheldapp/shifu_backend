from django.urls import path, include
from rest_framework.routers import DefaultRouter

from . import views

router = DefaultRouter()
router.register(r'organizations', views.OrganizationViewSet, basename='organization')

urlpatterns = [
    path('register/', views.RegisterView.as_view(), name='register'),
    path('login/', views.LoginView.as_view(), name='login'),
    path('google/', views.GoogleLoginView.as_view(), name='google-login'),
    path('me/', views.MeView.as_view(), name='me'),
    path('accept-invitation/', views.AcceptInvitationView.as_view(), name='accept-invitation'),
    path('', include(router.urls)),
]
