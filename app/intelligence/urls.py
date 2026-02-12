from django.urls import path, include
from rest_framework.routers import DefaultRouter
from . import views

app_name = 'intelligence'

router = DefaultRouter()
router.register(r'responses', views.ResponseIntelligenceViewSet, basename='response-intelligence')
router.register(r'snapshots', views.CompetitiveSnapshotViewSet, basename='competitive-snapshot')
router.register(r'graph', views.KnowledgeGraphViewSet, basename='knowledge-graph')

urlpatterns = [
    path('', include(router.urls)),
    path('brands/<str:brand_id>/summary/', views.brand_intelligence_summary, name='brand-intelligence-summary'),
    path('runs/<uuid:run_id>/', views.run_intelligence, name='run-intelligence'),
    path('brands/<str:brand_id>/graph-data/', views.knowledge_graph_data, name='knowledge-graph-data'),
    path('citations/', views.citations_list, name='citations-list'),
]
