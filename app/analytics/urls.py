from django.urls import path
from . import views

urlpatterns = [
    # Vulnerabilities
    path('vulnerabilities/', views.vulnerability_list, name='vulnerability-list'),
    path('vulnerabilities/<int:pk>/', views.vulnerability_detail, name='vulnerability-detail'),
    path('vulnerabilities/analyze/', views.vulnerability_analyze, name='vulnerability-analyze'),

    # Narratives
    path('narratives/', views.narrative_list, name='narrative-list'),
    path('narratives/<int:pk>/', views.narrative_detail, name='narrative-detail'),
    path('narratives/timeline/', views.narrative_timeline, name='narrative-timeline'),
    path('narratives/snapshot/', views.narrative_snapshot_create, name='narrative-snapshot-create'),

    # Alerts
    path('alerts/', views.alert_list, name='alert-list'),
    path('alerts/<int:pk>/read/', views.alert_mark_read, name='alert-mark-read'),
    path('alerts/<int:pk>/dismiss/', views.alert_dismiss, name='alert-dismiss'),
    path('alerts/unread-count/', views.alert_unread_count, name='alert-unread-count'),
]
