from django.urls import path
from . import views

app_name = 'reports'

urlpatterns = [
    path('generate/', views.generate_report, name='generate'),
    path('', views.list_reports, name='list'),
    path('<int:pk>/', views.report_detail, name='detail'),
    path('<int:pk>/download/', views.download_report, name='download'),
]
