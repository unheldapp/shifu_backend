"""
API views for the Category Intelligence Engine.
"""
import dataclasses
import logging
import threading

from rest_framework import viewsets, views, status
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.permissions import IsAuthenticated
from django.shortcuts import get_object_or_404

from app.accounts.mixins import OrgScopedQuerysetMixin

from .models import (
    CategoryProfile,
    CategoryScan,
    CategoryPrompt,
    CategoryBrandMention,
    CategoryBrandIndex,
    ConversationThread,
    ConversationTurn,
)
from .serializers import (
    CategoryProfileSerializer,
    CategoryProfileListSerializer,
    CategoryScanSerializer,
    CategoryPromptSerializer,
    CategoryBrandMentionSerializer,
    CategoryBrandIndexSerializer,
    ScanComparisonSerializer,
    ConversationThreadSerializer,
    ConversationThreadListSerializer,
    ConversationTurnSerializer,
    ConversationFunnelSummarySerializer,
)

from rest_framework.permissions import AllowAny

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Background dispatch helper (Celery fallback — same pattern as sampling app)
# ---------------------------------------------------------------------------

def _dispatch_scan(scan, use_llm_extraction=True):
    """Run a category scan pipeline in a background thread (Celery fallback)."""

    def _run():
        import django
        django.setup()
        from app.category.models import CategoryScan as CS

        try:
            scan_obj = CS.objects.get(pk=scan.pk)

            # Step 1 — Execute prompts against AI models (multi-model aware)
            from app.category.scan_service import CategoryScanService
            svc = CategoryScanService()
            svc.execute_scan(scan_obj)
            logger.info("Scan %s prompt execution complete", scan_obj.pk)

            # Step 2 — Extract brand mentions from responses
            scan_obj.mark_status('extracting')
            from app.category.extraction_service import CategoryExtractionService
            CategoryExtractionService().extract_from_scan(
                scan_obj, use_llm=use_llm_extraction,
            )
            logger.info("Scan %s extraction complete", scan_obj.pk)

            # Step 3 — Compute aggregated metrics / brand index
            scan_obj.mark_status('computing_metrics')
            from app.category.metrics_service import CategoryMetricsService
            CategoryMetricsService().compute_metrics(scan_obj)
            logger.info("Scan %s metrics complete", scan_obj.pk)

            # Step 4 — Multi-turn conversation simulation (non-fatal)
            try:
                logger.info("Scan %s starting multi-turn conversations", scan_obj.pk)
                from app.category.conversation_service import ConversationService
                conv_svc = ConversationService()
                conv_results = conv_svc.run_conversations_for_scan(scan_obj)
                logger.info(
                    "Scan %s multi-turn complete — %d/%d threads",
                    scan_obj.pk,
                    conv_results.get('threads_completed', 0),
                    conv_results.get('threads_created', 0),
                )

                # Merge funnel metrics into brand indices
                if conv_results.get('threads_completed', 0) > 0:
                    try:
                        funnel_metrics = conv_svc.compute_scan_funnel_metrics(scan_obj)
                        if funnel_metrics:
                            from app.category.metrics_service import CategoryMetricsService as CMS
                            CMS().merge_funnel_metrics(scan_obj, funnel_metrics)
                            logger.info(
                                "Scan %s funnel metrics merged for %d brands",
                                scan_obj.pk, len(funnel_metrics),
                            )
                    except Exception as funnel_exc:
                        logger.warning(
                            "Scan %s funnel metric merge failed (non-fatal): %s",
                            scan_obj.pk, funnel_exc,
                        )
            except Exception as exc:
                logger.warning(
                    "Scan %s multi-turn conversations failed (non-fatal): %s",
                    scan_obj.pk, exc,
                )

            # Step 5 — Pipeline integration (Pinecone + Neo4j, non-fatal)
            try:
                scan_obj.mark_status('integrating')
                from app.category.pipeline_integration import PipelineIntegrationService
                PipelineIntegrationService().run_full_integration(scan_obj)
                logger.info("Scan %s pipeline integration complete", scan_obj.pk)
            except Exception as exc:
                logger.warning(
                    "Scan %s pipeline integration failed (non-fatal): %s",
                    scan_obj.pk, exc,
                )

            # Step 6 — Drift detection (compare with previous scan, non-fatal)
            try:
                from app.category.drift_service import CategoryDriftService
                drift_svc = CategoryDriftService()
                drift_report = drift_svc.compute_drift(scan_obj)
                if drift_report:
                    drift_svc.persist_drift_report(scan_obj, drift_report)
                    logger.info("Scan %s drift computed", scan_obj.pk)
            except Exception as exc:
                logger.warning(
                    "Scan %s drift detection failed (non-fatal): %s",
                    scan_obj.pk, exc,
                )

            scan_obj.mark_completed()
            logger.info("Scan %s pipeline finished successfully", scan_obj.pk)
        except Exception as exc:
            logger.exception("Scan %s pipeline failed: %s", scan.pk, exc)
            try:
                scan_obj = CS.objects.get(pk=scan.pk)
                scan_obj.mark_failed(str(exc))
            except Exception:
                pass

    thread = threading.Thread(target=_run, daemon=True)
    thread.start()


# ---------------------------------------------------------------------------
# CategoryProfile — CRUD + generate-prompts / run-scan / latest-scan
# ---------------------------------------------------------------------------

class CategoryProfileViewSet(OrgScopedQuerysetMixin, viewsets.ModelViewSet):
    """
    CRUD for category profiles.

    Endpoints:
      GET    /api/category/profiles/                         — list all
      POST   /api/category/profiles/                         — create new
      GET    /api/category/profiles/{slug}/                  — detail (by slug)
      PUT    /api/category/profiles/{slug}/                  — full update
      PATCH  /api/category/profiles/{slug}/                  — partial update
      DELETE /api/category/profiles/{slug}/                  — delete

    Custom actions:
      POST   /api/category/profiles/{slug}/generate-prompts/ — generate prompts
      POST   /api/category/profiles/{slug}/run-scan/         — launch a scan
      GET    /api/category/profiles/{slug}/latest-scan/      — latest completed scan
    """

    queryset = CategoryProfile.objects.all()
    permission_classes = [IsAuthenticated]
    org_filter_path = 'organization'
    lookup_field = 'slug'

    def get_serializer_class(self):
        if self.action == 'list':
            return CategoryProfileListSerializer
        return CategoryProfileSerializer

    def get_queryset(self):
        queryset = super().get_queryset()

        industry = self.request.query_params.get('industry')
        if industry:
            queryset = queryset.filter(industry=industry)

        is_active = self.request.query_params.get('is_active')
        if is_active is not None:
            queryset = queryset.filter(is_active=is_active.lower() in ('true', '1'))

        return queryset.select_related('created_by', 'organization')

    def perform_create(self, serializer):
        """Assign the requesting user and their org on creation."""
        user = self.request.user
        org = None
        if hasattr(user, 'memberships'):
            membership = user.memberships.first()
            if membership:
                org = membership.organization
        serializer.save(created_by=user, organization=org)

    # -- Custom actions ------------------------------------------------------

    @action(detail=True, methods=['post'], url_path='generate-prompts')
    def generate_prompts(self, request, slug=None):
        """
        Generate category-level prompts for this profile.

        Creates CategoryPrompt records using the CategoryPromptService.
        Returns the prompt stats and count of created prompts.
        """
        profile = self.get_object()

        from app.category.prompt_service import CategoryPromptService
        svc = CategoryPromptService()
        prompt_dicts = svc.generate_prompts_for_category(profile)

        # Bulk-create CategoryPrompt records
        created = []
        for pd in prompt_dicts:
            prompt = CategoryPrompt.objects.create(
                category=profile,
                text=pd.get('text', ''),
                stage=pd.get('stage', 'awareness'),
                dimension=pd.get('dimension', ''),
                intent_type=pd.get('intent_type', 'explain'),
                persona=pd.get('persona', ''),
                prompt_role=pd.get('prompt_role', 'canonical'),
                source=pd.get('source', 'ai_generated'),
                confidence_score=pd.get('confidence_score', 0.50),
                metadata=pd.get('metadata', {}),
            )
            created.append(prompt)

        stats = svc.get_prompt_stats(created)

        return Response(
            {
                'message': f'Generated {len(created)} prompts for "{profile.name}".',
                'prompts_created': len(created),
                'stats': stats,
            },
            status=status.HTTP_201_CREATED,
        )

    @action(detail=True, methods=['post'], url_path='run-scan')
    def run_scan(self, request, slug=None):
        """
        Launch a full category scan in the background.

        Accepts optional body params:
          - scan_type: "full" | "sentinel" | "refresh" (default: "full")
          - model: single model name (default: "gpt-4o-mini")
          - models: list of model names for multi-model scan
          - use_llm_extraction: bool (default: true)

        Returns immediately with the scan ID and status 202 Accepted.
        """
        profile = self.get_object()

        scan_type = request.data.get('scan_type', 'full')
        model = request.data.get('model', 'gpt-4o-mini')
        models_list = request.data.get('models', None)
        use_llm_extraction = request.data.get('use_llm_extraction', True)

        # Create the scan record
        from app.category.scan_service import CategoryScanService
        svc = CategoryScanService()
        scan = svc.create_scan(
            category=profile,
            scan_type=scan_type,
            model=model,
            models=models_list,
            metadata={'created_via': 'api', 'use_llm_extraction': use_llm_extraction},
        )

        # Dispatch to background thread (non-blocking)
        _dispatch_scan(scan, use_llm_extraction=use_llm_extraction)

        serializer = CategoryScanSerializer(scan)
        return Response(
            {
                'message': 'Scan started. Poll the scan detail endpoint to check progress.',
                'scan': serializer.data,
            },
            status=status.HTTP_202_ACCEPTED,
        )

    @action(detail=True, methods=['get'], url_path='latest-scan')
    def latest_scan(self, request, slug=None):
        """
        Return the most recent completed scan and its leaderboard.
        """
        profile = self.get_object()
        scan = profile.scans.filter(status='completed').first()

        if not scan:
            return Response(
                {'error': 'No completed scans found for this category.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        from app.category.metrics_service import CategoryMetricsService
        leaderboard = CategoryMetricsService().get_leaderboard(scan)

        scan_data = CategoryScanSerializer(scan).data
        return Response({
            'scan': scan_data,
            'leaderboard': leaderboard,
        })

    @action(detail=True, methods=['post'], url_path='run-sentinel')
    def run_sentinel(self, request, slug=None):
        """Run a sentinel (lightweight monitoring) scan."""
        profile = self.get_object()
        model = request.data.get('model', 'gpt-4o-mini')

        from app.category.sentinel_service import SentinelService
        svc = SentinelService()
        scan = svc.run_sentinel_scan(profile, model=model)

        # Get the sentinel report
        report_data = (scan.metadata or {}).get('sentinel_report', {})

        serializer = CategoryScanSerializer(scan)
        return Response({
            'message': 'Sentinel scan completed.',
            'scan': serializer.data,
            'sentinel_report': report_data,
        })

    @action(detail=True, methods=['get'], url_path='sentinel-history')
    def sentinel_history(self, request, slug=None):
        """Return recent sentinel scan history."""
        profile = self.get_object()
        limit = int(request.query_params.get('limit', 20))

        from app.category.sentinel_service import SentinelService
        history = SentinelService().get_sentinel_history(profile, limit=limit)
        return Response(history)

    @action(detail=True, methods=['post'], url_path='run-mutation')
    def run_mutation(self, request, slug=None):
        """Run a prompt mutation experiment."""
        profile = self.get_object()
        mutation_type = request.data.get('mutation_type', 'price_modifier')
        model = request.data.get('model', 'gpt-4o-mini')

        from app.category.mutation_service import PromptMutationService
        svc = PromptMutationService()

        result = svc.run_mutation_experiment(profile, mutation_type=mutation_type, model=model)
        return Response(dataclasses.asdict(result), status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'], url_path='mutation-history')
    def mutation_history(self, request, slug=None):
        """Return recent mutation experiment results."""
        profile = self.get_object()
        limit = int(request.query_params.get('limit', 10))

        from app.category.mutation_service import PromptMutationService
        history = PromptMutationService().get_experiment_history(profile, limit=limit)
        return Response(history)

    @action(detail=True, methods=['post'], url_path='run-perturbation')
    def run_perturbation(self, request, slug=None):
        """
        Run prompt perturbation / sensitivity analysis experiment.

        Tests how specific modifiers affect brand visibility for a base prompt.
        Outputs a sensitivity matrix showing which brands own which territories.

        Body params:
          - base_prompt: Base prompt to perturb (required)
          - dimensions: List of modifier dimensions (e.g., ['skin_type', 'price'])
          - model: AI model to use (default: gpt-4o-mini)
          - repetitions: Number of repetitions per perturbation (default: 1)
          - progressive: Use progressive perturbation for cost savings (default: true)

        Returns scan ID and perturbation stats.
        """
        profile = self.get_object()

        base_prompt = request.data.get('base_prompt')
        if not base_prompt:
            return Response(
                {'error': 'base_prompt is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        dimensions = request.data.get('dimensions', ['price', 'use_case'])
        model = request.data.get('model', 'gpt-4o-mini')
        repetitions = int(request.data.get('repetitions', 1))
        progressive = request.data.get('progressive', True)

        from app.category.perturbation_service import PerturbationAnalysisService
        svc = PerturbationAnalysisService()

        # Generate perturbations to estimate cost
        perturbations = svc.generate_perturbations(
            base_prompt=base_prompt,
            dimensions=dimensions,
            category_name=profile.name,
            progressive=progressive,
        )
        total_executions = len(perturbations) * repetitions

        # Run experiment (synchronous)
        scan = svc.run_perturbation_experiment(
            category=profile,
            base_prompt=base_prompt,
            dimensions=dimensions,
            model=model,
            repetitions=repetitions,
            progressive=progressive,
        )

        return Response({
            'message': f'Perturbation experiment completed for "{base_prompt[:50]}".',
            'scan_id': str(scan.id),
            'base_prompt': base_prompt,
            'dimensions_tested': dimensions,
            'perturbations_generated': len(perturbations),
            'total_executions': total_executions,
            'status': scan.status,
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'], url_path='perturbation-history')
    def perturbation_history(self, request, slug=None):
        """Return recent perturbation experiment results."""
        profile = self.get_object()
        limit = int(request.query_params.get('limit', 10))

        from app.category.perturbation_service import PerturbationAnalysisService
        history = PerturbationAnalysisService().get_experiment_history(profile, limit=limit)
        return Response(history)

    @action(detail=True, methods=['get'], url_path='brand-trend')
    def brand_trends_single(self, request, slug=None):
        """Return trajectory/trend data for a specific brand in this category."""
        profile = self.get_object()
        brand_name = request.query_params.get('brand_name')
        
        if not brand_name:
            return Response(
                {'error': 'Brand name is required.'}, 
                status=status.HTTP_400_BAD_REQUEST
            )

        from app.category.action_service import CategoryActionService
        from app.category.models import CategoryBrandIndex
        
        # Get trajectory data using existing service
        action_service = CategoryActionService()
        trajectory_data = action_service.get_brand_trajectory(
            category=profile,
            brand_name=brand_name,
            limit=20  # Get more data points for trends
        )
        
        if not trajectory_data:
            return Response({
                'brand': brand_name,
                'category': profile.slug,
                'data_points': [],
                'summary': {
                    'total_scans': 0,
                    'trend_direction': 'no_data',
                    'avg_mention_rate': 0,
                    'best_rank': None,
                    'worst_rank': None
                }
            })

        # Calculate deltas and summary
        data_points = []
        mention_rates = []
        ranks = []
        
        for i, point in enumerate(trajectory_data):
            mention_rate_delta = None
            if i > 0:
                prev_mention_rate = float(trajectory_data[i-1]['mention_rate'])
                curr_mention_rate = float(point['mention_rate'])
                mention_rate_delta = round(curr_mention_rate - prev_mention_rate, 1)
            
            data_points.append({
                'scan_id': point['scan_id'],
                'scan_date': point['date'],
                'mention_rate': float(point['mention_rate']),
                'share_of_voice': float(point['sov']),
                'first_mention_share': float(point['fms']),
                'sentiment_score': float(point['sentiment']),
                'rank': point['rank'],
                'mention_rate_delta': mention_rate_delta
            })
            
            mention_rates.append(float(point['mention_rate']))
            ranks.append(point['rank'])

        # Compute summary
        avg_mention_rate = sum(mention_rates) / len(mention_rates) if mention_rates else 0
        
        # Trend direction based on first and last mention rates
        trend_direction = 'stable'
        if len(mention_rates) >= 2:
            first_half_avg = sum(mention_rates[:len(mention_rates)//2]) / (len(mention_rates)//2)
            second_half_avg = sum(mention_rates[len(mention_rates)//2:]) / (len(mention_rates) - len(mention_rates)//2)
            
            if second_half_avg > first_half_avg + 2:
                trend_direction = 'rising'
            elif second_half_avg < first_half_avg - 2:
                trend_direction = 'declining'

        return Response({
            'brand': brand_name,
            'category': profile.slug,
            'data_points': data_points,
            'summary': {
                'total_scans': len(data_points),
                'trend_direction': trend_direction,
                'avg_mention_rate': round(avg_mention_rate, 2),
                'best_rank': min(ranks) if ranks else None,
                'worst_rank': max(ranks) if ranks else None
            }
        })

    @action(detail=True, methods=['get'], url_path='brand-trends')
    def brand_trends_all(self, request, slug=None):
        """Return trend data for ALL brands in this category (top 20 by latest mention rate)."""
        profile = self.get_object()
        
        from app.category.models import CategoryScan, CategoryBrandIndex
        
        # Get the latest completed scan to identify top brands
        latest_scan = CategoryScan.objects.filter(
            category=profile,
            status='completed'
        ).order_by('-created_at').first()
        
        if not latest_scan:
            return Response({
                'category': profile.slug,
                'brands': [],
                'total_brands': 0
            })

        # Get top 20 brands by mention rate from latest scan
        top_brands = CategoryBrandIndex.objects.filter(
            scan=latest_scan
        ).order_by('-mention_rate')[:20]
        
        from app.category.action_service import CategoryActionService
        action_service = CategoryActionService()
        
        brand_trends = []
        for brand_index in top_brands:
            trajectory_data = action_service.get_brand_trajectory(
                category=profile,
                brand_name=brand_index.brand_name,
                limit=10  # Compact time series
            )
            
            # Simplified data points for overview
            compact_data = []
            for point in trajectory_data:
                compact_data.append({
                    'date': point['date'],
                    'mention_rate': float(point['mention_rate']),
                    'rank': point['rank']
                })
            
            # Trend direction calculation
            mention_rates = [float(p['mention_rate']) for p in trajectory_data]
            trend_direction = 'stable'
            if len(mention_rates) >= 2:
                first = mention_rates[0]
                last = mention_rates[-1]
                if last > first + 2:
                    trend_direction = 'rising'
                elif last < first - 2:
                    trend_direction = 'declining'
            
            brand_trends.append({
                'brand_name': brand_index.brand_name,
                'current_mention_rate': float(brand_index.mention_rate),
                'current_rank': brand_index.rank,
                'trend_direction': trend_direction,
                'data_points': compact_data,
                'total_scans': len(trajectory_data)
            })

        return Response({
            'category': profile.slug,
            'brands': brand_trends,
            'total_brands': len(brand_trends)
        })

    @action(detail=True, methods=['get'], url_path='drift-history')
    def drift_history(self, request, slug=None):
        """Return recent drift reports for this category (last 10 scans worth of drift data with alerts)."""
        profile = self.get_object()
        limit = int(request.query_params.get('limit', 10))
        
        from app.category.models import CategoryScan
        
        # Get recent completed scans with drift data
        recent_scans = CategoryScan.objects.filter(
            category=profile,
            status='completed'
        ).order_by('-created_at')[:limit]
        
        drift_reports = []
        for scan in recent_scans:
            drift_data = (scan.metadata or {}).get('drift_report')
            if drift_data:
                # Extract key drift metrics and alerts
                drift_summary = {
                    'scan_id': str(scan.id),
                    'scan_date': (scan.completed_at or scan.created_at).isoformat(),
                    'drift_score': drift_data.get('overall_drift_score', 0),
                    'alerts': drift_data.get('alerts', []),
                    'new_brands_count': len(drift_data.get('new_brands', [])),
                    'disappeared_brands_count': len(drift_data.get('disappeared_brands', [])),
                    'significant_changes': drift_data.get('significant_changes', []),
                    'market_volatility': drift_data.get('market_volatility', 'low')
                }
                drift_reports.append(drift_summary)
        
        return Response({
            'category': profile.slug,
            'drift_reports': drift_reports,
            'total_reports': len(drift_reports)
        })
        
    @action(detail=True, methods=['get'], url_path='prompt-tiers')
    def prompt_tiers(self, request, slug=None):
        """
        Return tier distribution and cost estimates for this category's prompts.
        
        Returns:
            JSON with tier counts, estimated costs, and breakdown by stage.
        """
        profile = self.get_object()
        
        from django.db.models import Count
        from decimal import Decimal
        
        # Get tier distribution
        tier_counts = (
            CategoryPrompt.objects
            .filter(category=profile, is_active=True)
            .values('tier')
            .annotate(count=Count('id'))
            .order_by('tier')
        )
        
        # Convert to dict for easier access
        tier_data = {item['tier']: item['count'] for item in tier_counts}
        total_prompts = sum(tier_data.values())
        
        # Estimate costs (assuming gpt-4o-mini at $0.15/$0.60 per 1M tokens)
        # Rough estimate: ~150 tokens per prompt execution
        cost_per_prompt = Decimal('0.0002')  # $0.0002 per prompt
        
        tier1_count = tier_data.get(1, 0)
        tier2_count = tier_data.get(2, 0)
        tier3_count = tier_data.get(3, 0)
        
        tier1_cost = tier1_count * cost_per_prompt
        tier2_cost = (tier1_count + tier2_count) * cost_per_prompt
        tier3_cost = total_prompts * cost_per_prompt
        
        # Get breakdown by stage
        stage_breakdown = (
            CategoryPrompt.objects
            .filter(category=profile, is_active=True)
            .values('stage', 'tier')
            .annotate(count=Count('id'))
            .order_by('stage', 'tier')
        )
        
        by_stage = {}
        for item in stage_breakdown:
            stage = item['stage']
            tier = item['tier']
            count = item['count']
            
            if stage not in by_stage:
                by_stage[stage] = {'tier_1': 0, 'tier_2': 0, 'tier_3': 0}
            
            by_stage[stage][f'tier_{tier}'] = count
        
        return Response({
            'total_prompts': total_prompts,
            'tier_1': {
                'count': tier1_count,
                'estimated_cost': f'${tier1_cost:.4f}',
                'description': 'Core prompts - run every scan'
            },
            'tier_2': {
                'count': tier2_count,
                'estimated_cost': f'${tier2_cost:.4f}',
                'description': 'Deep prompts - run monthly/on-demand (includes Tier 1)'
            },
            'tier_3': {
                'count': tier3_count,
                'estimated_cost': f'${tier3_cost:.4f}',
                'description': 'Exhaustive prompts - run quarterly (all prompts)'
            },
            'by_stage': by_stage,
            'scan_types': {
                'full': {
                    'max_tier': 1,
                    'prompts': tier1_count,
                    'estimated_cost': f'${tier1_cost:.4f}'
                },
                'deep': {
                    'max_tier': 2,
                    'prompts': tier1_count + tier2_count,
                    'estimated_cost': f'${tier2_cost:.4f}'
                },
                'exhaustive': {
                    'max_tier': 3,
                    'prompts': total_prompts,
                    'estimated_cost': f'${tier3_cost:.4f}'
                }
            }
        })


# ---------------------------------------------------------------------------
# CategoryScan — read-only + statistics / leaderboard / summary / mentions
# ---------------------------------------------------------------------------

class CategoryScanViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """
    Read-only access to category scan results.

    Endpoints:
      GET /api/category/scans/                      — list all scans
      GET /api/category/scans/{id}/                  — scan detail

    Custom actions:
      GET /api/category/scans/{id}/statistics/       — detailed scan stats
      GET /api/category/scans/{id}/leaderboard/      — top brands
      GET /api/category/scans/{id}/summary/          — high-level summary
      GET /api/category/scans/{id}/mentions/         — all brand mentions
      GET /api/category/scans/{id}/brand-index/      — all brand index records
    """

    queryset = CategoryScan.objects.all()
    serializer_class = CategoryScanSerializer
    permission_classes = [IsAuthenticated]
    org_filter_path = 'category__organization'

    def get_queryset(self):
        queryset = super().get_queryset()

        category_slug = self.request.query_params.get('category')
        if category_slug:
            queryset = queryset.filter(category__slug=category_slug)

        status_filter = self.request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        scan_type = self.request.query_params.get('scan_type')
        if scan_type:
            queryset = queryset.filter(scan_type=scan_type)

        return queryset.select_related('category')

    # -- Custom actions ------------------------------------------------------

    @action(detail=True, methods=['get'])
    def statistics(self, request, pk=None):
        """Return detailed scan statistics."""
        scan = self.get_object()
        from app.category.scan_service import CategoryScanService
        stats = CategoryScanService().get_scan_statistics(scan)
        return Response(stats)

    @action(detail=True, methods=['get'])
    def leaderboard(self, request, pk=None):
        """
        Return the brand leaderboard for this scan.

        Query params:
          - top_n: number of brands to return (default: 20)
        """
        scan = self.get_object()
        top_n = int(request.query_params.get('top_n', 20))

        from app.category.metrics_service import CategoryMetricsService
        leaderboard = CategoryMetricsService().get_leaderboard(scan, top_n=top_n)
        return Response(leaderboard)

    @action(detail=True, methods=['get'])
    def summary(self, request, pk=None):
        """Return a high-level category summary for this scan."""
        scan = self.get_object()
        from app.category.metrics_service import CategoryMetricsService
        summary_data = CategoryMetricsService().get_category_summary(scan)
        return Response(summary_data)

    @action(detail=True, methods=['get'])
    def mentions(self, request, pk=None):
        """
        Return a paginated list of brand mentions for this scan.

        Query params:
          - brand_name: filter by brand name (case-insensitive)
          - role: filter by mention role
          - sentiment: filter by sentiment
        """
        scan = self.get_object()
        qs = CategoryBrandMention.objects.filter(scan=scan)

        brand_name = request.query_params.get('brand_name')
        if brand_name:
            qs = qs.filter(brand_name__iexact=brand_name)

        role = request.query_params.get('role')
        if role:
            qs = qs.filter(role=role)

        sentiment = request.query_params.get('sentiment')
        if sentiment:
            qs = qs.filter(sentiment=sentiment)

        qs = qs.select_related('execution')

        page = self.paginate_queryset(qs)
        if page is not None:
            serializer = CategoryBrandMentionSerializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = CategoryBrandMentionSerializer(qs, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'], url_path='brand-index')
    def brand_index(self, request, pk=None):
        """
        Return all brand index records for this scan.

        Query params:
          - brand_name: filter by brand name (case-insensitive)
        """
        scan = self.get_object()
        qs = CategoryBrandIndex.objects.filter(scan=scan)

        brand_name = request.query_params.get('brand_name')
        if brand_name:
            qs = qs.filter(brand_name__iexact=brand_name)

        serializer = CategoryBrandIndexSerializer(qs, many=True)
        return Response(serializer.data)

    @action(detail=True, methods=['get'])
    def drift(self, request, pk=None):
        """Return the drift report for this scan (computed during pipeline)."""
        scan = self.get_object()
        drift_data = (scan.metadata or {}).get('drift_report')
        if not drift_data:
            return Response({'error': 'No drift report available for this scan.'}, status=status.HTTP_404_NOT_FOUND)
        return Response(drift_data)

    @action(detail=True, methods=['post'])
    def actions(self, request, pk=None):
        """Generate action recommendations for a brand based on this scan."""
        scan = self.get_object()
        brand_name = request.data.get('brand_name')
        if not brand_name:
            return Response({'error': 'brand_name is required.'}, status=status.HTTP_400_BAD_REQUEST)

        from app.category.action_service import CategoryActionService
        svc = CategoryActionService()
        recommendations = svc.generate_recommendations(scan, brand_name)
        return Response(recommendations)

    @action(detail=True, methods=['get'], url_path='brand-trajectory')
    def brand_trajectory(self, request, pk=None):
        """Return the trajectory (historical metrics) for a brand across scans."""
        scan = self.get_object()
        brand_name = request.query_params.get('brand_name')
        if not brand_name:
            return Response({'error': 'brand_name query param is required.'}, status=status.HTTP_400_BAD_REQUEST)

        from app.category.action_service import CategoryActionService
        trajectory = CategoryActionService().get_brand_trajectory(scan.category, brand_name)
        return Response(trajectory)

    @action(detail=True, methods=['get'])
    def integration(self, request, pk=None):
        """Return pipeline integration data (embeddings, graph, clusters)."""
        scan = self.get_object()
        integration_data = (scan.metadata or {}).get('integration_results')
        narrative_clusters = (scan.metadata or {}).get('narrative_clusters')
        dominance_scores = (scan.metadata or {}).get('dominance_scores')

        return Response({
            'integration': integration_data,
            'narrative_clusters': narrative_clusters,
            'dominance_scores': dominance_scores,
        })

    @action(detail=True, methods=['post'], url_path='run-conversations')
    def run_conversations(self, request, pk=None):
        """
        Trigger multi-turn conversations for this scan.

        Accepts optional body params:
          - max_threads: max parallel conversation threads (default: 20)
          - max_seeds_per_stage: max seed prompts per stage (default: 4)
          - model: AI model to use (default: scan.model_used)

        Returns immediately with conversation stats.
        """
        scan = self.get_object()

        if scan.status not in ['completed', 'running']:
            return Response(
                {'error': 'Scan must be completed or running to trigger conversations.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        max_threads = int(request.data.get('max_threads', 20))
        max_seeds = int(request.data.get('max_seeds_per_stage', 4))
        model = request.data.get('model', scan.model_used.split(',')[0].strip())

        from app.category.conversation_service import ConversationService
        conv_svc = ConversationService()

        # Run conversations synchronously (returns when done)
        results = conv_svc.run_conversations_for_scan(
            scan,
            max_threads=max_threads,
            max_seeds_per_stage=max_seeds,
            model=model,
        )

        # Merge funnel metrics into brand indices
        if results.get('threads_completed', 0) > 0:
            try:
                funnel_metrics = conv_svc.compute_scan_funnel_metrics(scan)
                if funnel_metrics:
                    from app.category.metrics_service import CategoryMetricsService
                    CategoryMetricsService().merge_funnel_metrics(scan, funnel_metrics)
                    results['funnel_metrics_merged'] = len(funnel_metrics)
            except Exception as exc:
                logger.warning(
                    "Funnel metrics merge failed: %s", exc,
                )
                results['funnel_merge_error'] = str(exc)

        return Response({
            'message': f'Conversations completed: {results["threads_completed"]}/{results["threads_created"]} threads.',
            'results': results,
        }, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get'], url_path='perturbation-analysis')
    def perturbation_analysis(self, request, pk=None):
        """
        Get prompt perturbation / sensitivity analysis results.

        Returns:
          - base_prompt: The base prompt that was perturbed
          - dimensions_tested: List of dimensions tested
          - sensitivity_matrix: Brand × Modifier sensitivity scores
          - territory_map: Which brand owns which modifier
        """
        scan = self.get_object()

        if scan.scan_type != 'perturbation':
            return Response(
                {'error': 'This scan is not a perturbation experiment.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        metadata = scan.metadata or {}
        analysis = metadata.get('perturbation_analysis', {})

        if not analysis:
            return Response(
                {'error': 'Perturbation analysis not yet computed for this scan.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        return Response({
            'scan_id': str(scan.id),
            'base_prompt': metadata.get('base_prompt', ''),
            'dimensions_tested': metadata.get('dimensions_tested', []),
            'sensitivity_matrix': analysis.get('sensitivity_matrix', {}),
            'territory_map': analysis.get('territory_map', {}),
            'perturbations_count': metadata.get('perturbations_count', 0),
            'repetitions': metadata.get('repetitions', 1),
            'progressive': metadata.get('progressive', False),
            'computed_at': analysis.get('computed_at', ''),
        })

    @action(detail=True, methods=['get'], url_path='brand-territories')
    def brand_territories(self, request, pk=None):
        """
        Get territory analysis for a specific brand.

        Query params:
          - brand_name: Brand name to analyze (required)

        Returns:
          - owned_territories: Modifiers where brand dominates (sensitivity >= +0.50)
          - advantage_modifiers: Modifiers where brand has advantage (+0.20 to +0.50)
          - neutral_modifiers: Neutral modifiers (-0.20 to +0.20)
          - weak_modifiers: Modifiers where brand is weak (-0.50 to -0.20)
          - invisible_in: Modifiers where brand disappears (sensitivity <= -0.50)
          - opportunities: Modifiers where brand ranks #2 and is close to #1
          - vulnerabilities: High-impact negative sensitivities
        """
        scan = self.get_object()

        if scan.scan_type != 'perturbation':
            return Response(
                {'error': 'This scan is not a perturbation experiment.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        brand_name = request.query_params.get('brand_name')
        if not brand_name:
            return Response(
                {'error': 'brand_name query param is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from app.category.perturbation_service import PerturbationAnalysisService
        svc = PerturbationAnalysisService()

        territories = svc.analyze_brand_territories(scan, brand_name)
        return Response(territories)

    @action(detail=True, methods=['get'], url_path='source-attribution')
    def source_attribution(self, request, pk=None):
        """
        Get source attribution analysis (the WHY layer).

        Returns citation sources for all brands in the scan.
        Shows which domains cite which brands and their authority scores.

        Requires scan to be run with Perplexity (citation-enabled model).
        """
        scan = self.get_object()

        from app.category.source_attribution_service import SourceAttributionService
        svc = SourceAttributionService()

        summary = svc.get_scan_source_summary(scan)
        return Response(summary)

    @action(detail=True, methods=['get'], url_path='brand-sources')
    def brand_sources(self, request, pk=None):
        """
        Get source profile for a specific brand.

        Query params:
          - brand_name: Brand name to analyze (required)

        Returns:
          - total_citations: Number of citations backing this brand
          - unique_domains: Number of unique domains citing this brand
          - avg_authority_score: Average authority score of citing sources
          - source_distribution: Citations by type (medical, beauty, social, etc.)
          - top_sources: Top domains citing this brand with URLs
        """
        scan = self.get_object()

        brand_name = request.query_params.get('brand_name')
        if not brand_name:
            return Response(
                {'error': 'brand_name query param is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from app.category.source_attribution_service import SourceAttributionService
        svc = SourceAttributionService()

        profile = svc.analyze_brand_sources(scan, brand_name)
        return Response(profile)

    @action(detail=True, methods=['get'], url_path='source-gaps')
    def source_gaps(self, request, pk=None):
        """
        Get source gap analysis between two brands.

        Query params:
          - brand: Your brand name (required)
          - competitor: Competitor brand name (required)

        Returns:
          - gaps: Domains where competitor has citations but you don't
          - strengths: Domains where you have more citations than competitor
        """
        scan = self.get_object()

        brand = request.query_params.get('brand')
        competitor = request.query_params.get('competitor')

        if not brand or not competitor:
            return Response(
                {'error': 'Both "brand" and "competitor" query params are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from app.category.source_attribution_service import SourceAttributionService
        svc = SourceAttributionService()

        gaps = svc.get_source_gap_analysis(scan, brand, competitor)
        return Response(gaps)

    @action(detail=True, methods=['get'], url_path='content-playbook')
    def content_playbook(self, request, pk=None):
        """
        Get content playbook with actionable recommendations.

        Query params:
          - brand_name: Brand name to analyze (required)
          - competitors: Optional comma-separated list of competitor names

        Returns:
          - recommendations: Prioritized list of content actions with:
            - priority: critical/high/medium/low
            - action: What to do
            - rationale: Why this matters
            - how: Tactical steps
            - estimated_impact: Impact if addressed
            - difficulty: Difficulty level
        """
        scan = self.get_object()

        brand_name = request.query_params.get('brand_name')
        if not brand_name:
            return Response(
                {'error': 'brand_name query param is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        competitors = request.query_params.get('competitors')
        competitor_list = None
        if competitors:
            competitor_list = [c.strip() for c in competitors.split(',')]

        from app.category.source_attribution_service import SourceAttributionService
        svc = SourceAttributionService()

        playbook = svc.generate_content_playbook(
            scan, brand_name, top_competitors=competitor_list
        )
        return Response(playbook)

    # -----------------------------------------------------------------------
    # Knowledge Graph Endpoints (Point 4)
    # -----------------------------------------------------------------------

    @action(detail=True, methods=['post'], url_path='build-knowledge-graph')
    def build_knowledge_graph(self, request, pk=None):
        """
        Build knowledge graph from scan responses.

        Body params:
          - use_llm: Whether to use LLM extraction (default: false)
          - llm_sample_rate: If use_llm=true, % of executions to process (default: 0.2)

        Returns:
          - stats: Edge counts, execution stats
        """
        scan = self.get_object()

        use_llm = request.data.get('use_llm', False)
        llm_sample_rate = request.data.get('llm_sample_rate', 0.2)

        from app.category.knowledge_graph_service import KnowledgeGraphService
        svc = KnowledgeGraphService()

        stats = svc.build_graph_for_scan(scan, use_llm=use_llm, llm_sample_rate=llm_sample_rate)
        return Response(stats)

    @action(detail=True, methods=['get'], url_path='knowledge-graph')
    def knowledge_graph(self, request, pk=None):
        """
        Get full knowledge graph for visualization.

        Query params:
          - limit: Max edges to return (default: 500)

        Returns:
          - nodes: List of nodes with centrality
          - edges: List of edges with weights
          - stats: Graph statistics
        """
        scan = self.get_object()

        limit = int(request.query_params.get('limit', 500))

        from app.category.knowledge_graph_service import KnowledgeGraphService
        svc = KnowledgeGraphService()

        graph = svc.get_full_graph(scan, limit=limit)
        return Response(graph)

    @action(detail=True, methods=['get'], url_path='brand-graph')
    def brand_graph(self, request, pk=None):
        """
        Get knowledge graph subgraph for a specific brand.

        Query params:
          - brand_name: Brand name (required)

        Returns:
          - brand: Brand name
          - total_edges: Edge count
          - ingredients: Brand's ingredient connections
          - problems: Brand's problem connections
          - adjectives: Brand's descriptive attributes
          - authorities: Brand's trust signals
          - co_occurring_brands: Brands mentioned alongside
        """
        scan = self.get_object()

        brand_name = request.query_params.get('brand_name')
        if not brand_name:
            return Response(
                {'error': 'brand_name query param is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from app.category.knowledge_graph_service import KnowledgeGraphService
        svc = KnowledgeGraphService()

        subgraph = svc.get_brand_subgraph(scan, brand_name)
        return Response(subgraph)

    @action(detail=True, methods=['get'], url_path='node-centrality')
    def node_centrality(self, request, pk=None):
        """
        Get node centrality scores.

        Query params:
          - node_type: Filter by node type (e.g., 'ingredient', 'problem')

        Returns:
          - List of nodes with centrality scores, sorted desc
        """
        scan = self.get_object()

        node_type = request.query_params.get('node_type')

        from app.category.knowledge_graph_service import KnowledgeGraphService
        svc = KnowledgeGraphService()

        centrality = svc.compute_node_centrality(scan, node_type=node_type)
        return Response(centrality)

    @action(detail=True, methods=['get'], url_path='graph-gaps')
    def graph_gaps(self, request, pk=None):
        """
        Identify knowledge graph gaps between brand and competitor.

        Query params:
          - brand: Your brand name (required)
          - competitor: Competitor brand name (required)

        Returns:
          - gaps: Nodes competitor has that you don't (by type)
          - strengths: Nodes you have that competitor doesn't
        """
        scan = self.get_object()

        brand = request.query_params.get('brand')
        competitor = request.query_params.get('competitor')

        if not brand or not competitor:
            return Response(
                {'error': 'Both brand and competitor query params are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from app.category.knowledge_graph_service import KnowledgeGraphService
        svc = KnowledgeGraphService()

        gaps = svc.analyze_graph_gaps(scan, brand, competitor)
        return Response(gaps)

    # -----------------------------------------------------------------------
    # Competitive Displacement Endpoints (Point 5)
    # -----------------------------------------------------------------------

    @action(detail=True, methods=['get'], url_path='competitive-adjacency')
    def competitive_adjacency(self, request, pk=None):
        """
        Get competitive adjacency matrix.

        Query params:
          - min_mention_rate: Minimum mention rate % to include (default: 5.0)

        Returns:
          - brands: List of brand names
          - matrix: Adjacency scores (brand i × brand j)
          - top_pairs: Most competitive pairs
        """
        scan = self.get_object()

        min_mention_rate = float(request.query_params.get('min_mention_rate', 5.0))

        from app.category.displacement_service import CompetitiveDisplacementService
        svc = CompetitiveDisplacementService()

        adjacency = svc.compute_adjacency_matrix(scan, min_mention_rate=min_mention_rate)
        return Response(adjacency)

    @action(detail=True, methods=['get'], url_path='displacement-matrix')
    def displacement_matrix(self, request, pk=None):
        """
        Get displacement matrix showing winner/loser dynamics.

        Query params:
          - modifier: Specific modifier to analyze (optional)

        Returns:
          - displacement: Who loses when each brand wins
          - beneficiaries: Who benefits when each brand doesn't win
        """
        scan = self.get_object()

        modifier = request.query_params.get('modifier')

        from app.category.displacement_service import CompetitiveDisplacementService
        svc = CompetitiveDisplacementService()

        displacement = svc.compute_displacement_matrix(scan, modifier=modifier)
        return Response(displacement)

    @action(detail=True, methods=['get'], url_path='substitution-flow')
    def substitution_flow(self, request, pk=None):
        """
        Analyze substitution patterns: if not X, then Y.

        Query params:
          - brand_name: Brand to analyze (required)

        Returns:
          - substitutes: Brands that fill the gap when brand is absent
          - baseline_mention_rate: Brand's baseline visibility
        """
        scan = self.get_object()

        brand_name = request.query_params.get('brand_name')
        if not brand_name:
            return Response(
                {'error': 'brand_name query param is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        from app.category.displacement_service import CompetitiveDisplacementService
        svc = CompetitiveDisplacementService()

        flow = svc.analyze_substitution_flow(scan, brand_name)
        return Response(flow)

    @action(detail=True, methods=['get'], url_path='overlap-heatmap')
    def overlap_heatmap(self, request, pk=None):
        """
        Generate competitive overlap heatmap data.

        Query params:
          - top_n: Number of top brands to include (default: 10)

        Returns:
          - brands: Brand names
          - heatmap: Overlap scores matrix
          - insights: Key competitive dynamics insights
        """
        scan = self.get_object()

        top_n = int(request.query_params.get('top_n', 10))

        from app.category.displacement_service import CompetitiveDisplacementService
        svc = CompetitiveDisplacementService()

        heatmap = svc.generate_overlap_heatmap(scan, top_n=top_n)
        return Response(heatmap)

    @action(detail=True, methods=['get'], url_path='discovered-brands')
    def discovered_brands(self, request, pk=None):
        """
        List discovered brand candidates for the scan's category.
        
        Query params:
          - status: Filter by status (pending/approved/rejected, default: all)
        
        Returns:
          - List of discovered brand candidates with:
            - brand_name: Canonical brand name 
            - mention_count: Total mentions across responses
            - prompt_count: Number of unique prompts it appeared in
            - sample_contexts: Up to 3 sample sentences for review
            - status: pending/approved/rejected
            - first_seen: When first discovered
            - last_seen: When last updated
        """
        scan = self.get_object()
        from app.category.models import DiscoveredBrand
        
        # Get discovered brands for this scan's category
        qs = DiscoveredBrand.objects.filter(category=scan.category)
        
        # Apply status filter if provided
        status_filter = request.query_params.get('status')
        if status_filter:
            qs = qs.filter(status=status_filter)
        
        # Order by mention count (most mentioned first) then by last seen
        qs = qs.order_by('-mention_count', '-last_seen')
        
        # Serialize the data manually (or add a serializer if needed)
        data = []
        for discovered in qs:
            data.append({
                'id': discovered.id,
                'brand_name': discovered.brand_name,
                'mention_count': discovered.mention_count,
                'prompt_count': discovered.prompt_count,
                'sample_contexts': discovered.sample_contexts,
                'status': discovered.status,
                'first_seen': discovered.first_seen,
                'last_seen': discovered.last_seen,
                'reviewed_at': discovered.reviewed_at,
            })
        
        return Response({
            'scan_id': str(scan.id),
            'category': scan.category.name,
            'discovered_brands': data,
            'count': len(data),
            'status_counts': {
                'pending': DiscoveredBrand.objects.filter(category=scan.category, status='pending').count(),
                'approved': DiscoveredBrand.objects.filter(category=scan.category, status='approved').count(),
                'rejected': DiscoveredBrand.objects.filter(category=scan.category, status='rejected').count(),
            }
        })


# ---------------------------------------------------------------------------
# CategoryPrompt — read-only with filtering
# ---------------------------------------------------------------------------

class CategoryPromptViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """
    Read-only access to category prompts.

    Endpoints:
      GET /api/category/prompts/       — list prompts
      GET /api/category/prompts/{id}/  — prompt detail

    Filters (query params):
      - category: category slug
      - stage: decision stage
      - prompt_role: canonical | exploratory | stress
      - intent_type: compare | explain | evaluate | warn | decide
    """

    queryset = CategoryPrompt.objects.all()
    serializer_class = CategoryPromptSerializer
    permission_classes = [IsAuthenticated]
    org_filter_path = 'category__organization'

    def get_queryset(self):
        queryset = super().get_queryset()

        category_slug = self.request.query_params.get('category')
        if category_slug:
            queryset = queryset.filter(category__slug=category_slug)

        stage = self.request.query_params.get('stage')
        if stage:
            queryset = queryset.filter(stage=stage)

        prompt_role = self.request.query_params.get('prompt_role')
        if prompt_role:
            queryset = queryset.filter(prompt_role=prompt_role)

        intent_type = self.request.query_params.get('intent_type')
        if intent_type:
            queryset = queryset.filter(intent_type=intent_type)

        return queryset.select_related('category')


# ---------------------------------------------------------------------------
# ScanComparison — drift analysis between two scans
# ---------------------------------------------------------------------------

class ScanComparisonView(views.APIView):
    """
    Compare two category scans for drift analysis.

    GET /api/category/compare/?current={scan_id}&previous={scan_id}
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        current_id = request.query_params.get('current')
        previous_id = request.query_params.get('previous')

        if not current_id or not previous_id:
            return Response(
                {'error': 'Both "current" and "previous" scan ID query params are required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        current_scan = get_object_or_404(CategoryScan, pk=current_id)
        previous_scan = get_object_or_404(CategoryScan, pk=previous_id)

        from app.category.metrics_service import CategoryMetricsService
        comparison = CategoryMetricsService().compare_scans(current_scan, previous_scan)

        # Attach scan IDs for the serializer
        comparison['current_scan_id'] = str(current_scan.pk)
        comparison['previous_scan_id'] = str(previous_scan.pk)

        serializer = ScanComparisonSerializer(comparison)
        return Response(serializer.data)


# ---------------------------------------------------------------------------
# Providers — list configured AI providers and models
# ---------------------------------------------------------------------------

class ProvidersView(views.APIView):
    """List all configured AI providers and their enabled models."""
    permission_classes = [IsAuthenticated]

    def get(self, request):
        from app.category.providers import ProviderRegistry
        registry = ProviderRegistry()

        providers = []
        for provider in registry.get_enabled_providers():
            providers.append({
                'name': provider.name,
                'display_name': provider.display_name,
                'models': provider.get_available_models(),
            })

        all_models = registry.get_all_enabled_models()

        return Response({
            'providers': providers,
            'all_enabled_models': all_models,
        })


# ---------------------------------------------------------------------------
# ConversationThread — multi-turn conversation simulation results
# ---------------------------------------------------------------------------

class ConversationThreadViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """
    Read-only access to multi-turn conversation threads.

    Endpoints:
      GET /api/category/conversations/             — list all threads
      GET /api/category/conversations/{id}/         — thread detail w/ turns

    Custom actions:
      GET /api/category/conversations/{id}/turns/   — turns for a thread
      GET /api/category/conversations/funnel-summary/ — aggregated funnel stats

    Filters (query params):
      - scan: filter by scan ID
      - category: filter by category slug
      - status: filter by status
      - model: filter by AI model used
    """

    queryset = ConversationThread.objects.all()
    permission_classes = [IsAuthenticated]
    org_filter_path = 'category__organization'

    def get_serializer_class(self):
        if self.action == 'list':
            return ConversationThreadListSerializer
        return ConversationThreadSerializer

    def get_queryset(self):
        queryset = super().get_queryset()

        scan_id = self.request.query_params.get('scan')
        if scan_id:
            queryset = queryset.filter(scan_id=scan_id)

        category_slug = self.request.query_params.get('category')
        if category_slug:
            queryset = queryset.filter(category__slug=category_slug)

        status_filter = self.request.query_params.get('status')
        if status_filter:
            queryset = queryset.filter(status=status_filter)

        model_filter = self.request.query_params.get('model')
        if model_filter:
            queryset = queryset.filter(model=model_filter)

        return queryset.select_related('category', 'seed_prompt').prefetch_related('turns')

    @action(detail=True, methods=['get'])
    def turns(self, request, pk=None):
        """Return all turns for a conversation thread."""
        thread = self.get_object()
        turns_qs = thread.turns.all().order_by('turn_number')
        serializer = ConversationTurnSerializer(turns_qs, many=True)
        return Response(serializer.data)

    @action(detail=False, methods=['get'], url_path='funnel-summary')
    def funnel_summary(self, request):
        """
        Aggregated funnel analysis for all threads in a scan.

        Required query params:
          - scan: scan ID

        Returns overall funnel statistics across all conversation threads.
        """
        scan_id = request.query_params.get('scan')
        if not scan_id:
            return Response(
                {'error': 'scan query param is required.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        scan = get_object_or_404(CategoryScan, pk=scan_id)
        threads = ConversationThread.objects.filter(scan=scan, status='completed')

        if not threads.exists():
            return Response(
                {'error': 'No completed conversation threads found for this scan.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        # Build funnel summary
        total_threads = threads.count()
        completed_threads = total_threads  # already filtered

        survival_rates = []
        turn1_brand_counts = []
        final_brand_counts = []
        all_survivors = {}
        all_eliminated = {}

        for thread in threads:
            sr = thread.funnel_survival_rate
            if sr is not None:
                survival_rates.append(sr)

            bbt = thread.brands_by_turn or {}
            turns_sorted = sorted(bbt.keys(), key=lambda x: int(x) if x.isdigit() else 0)
            if turns_sorted:
                first_brands = bbt.get(turns_sorted[0], [])
                last_brands = bbt.get(turns_sorted[-1], [])
                turn1_brand_counts.append(len(first_brands))
                final_brand_counts.append(len(last_brands))

            for b in thread.survivor_brands:
                all_survivors[b] = all_survivors.get(b, 0) + 1
            for b in thread.eliminated_brands:
                all_eliminated[b] = all_eliminated.get(b, 0) + 1

        avg_survival = (sum(survival_rates) / len(survival_rates)) if survival_rates else 0
        avg_t1 = (sum(turn1_brand_counts) / len(turn1_brand_counts)) if turn1_brand_counts else 0
        avg_final = (sum(final_brand_counts) / len(final_brand_counts)) if final_brand_counts else 0

        most_resilient = sorted(all_survivors.items(), key=lambda x: -x[1])[:10]
        most_eliminated_list = sorted(all_eliminated.items(), key=lambda x: -x[1])[:10]

        # Recommendation consistency: how often the #1 brand from turn 1 stays #1
        consistency_hits = 0
        consistency_total = 0
        for thread in threads:
            bbt = thread.brands_by_turn or {}
            turns_sorted = sorted(bbt.keys(), key=lambda x: int(x) if x.isdigit() else 0)
            if len(turns_sorted) >= 2:
                first_brands = bbt.get(turns_sorted[0], [])
                last_brands = bbt.get(turns_sorted[-1], [])
                if first_brands and last_brands:
                    consistency_total += 1
                    if first_brands[0] == last_brands[0]:
                        consistency_hits += 1

        rec_consistency = (consistency_hits / consistency_total) if consistency_total else 0

        # Top elimination triggers across all threads
        trigger_counts = {}
        for thread in threads:
            fd = thread.funnel_data or {}
            for t_data in fd.values():
                if isinstance(t_data, dict):
                    for trigger in t_data.get('elimination_triggers', []):
                        trigger_counts[trigger] = trigger_counts.get(trigger, 0) + 1
        top_triggers = sorted(trigger_counts.items(), key=lambda x: -x[1])[:10]

        summary_data = {
            'total_threads': total_threads,
            'completed_threads': completed_threads,
            'avg_survival_rate': round(avg_survival, 4),
            'avg_brands_turn_1': round(avg_t1, 1),
            'avg_brands_final': round(avg_final, 1),
            'most_resilient_brands': [
                {'brand': b, 'survived_count': c} for b, c in most_resilient
            ],
            'most_eliminated_brands': [
                {'brand': b, 'eliminated_count': c} for b, c in most_eliminated_list
            ],
            'recommendation_consistency': round(rec_consistency, 4),
            'top_elimination_triggers': [
                {'trigger': t, 'count': c} for t, c in top_triggers
            ],
        }

        serializer = ConversationFunnelSummarySerializer(summary_data)
        return Response(serializer.data)


# ---------------------------------------------------------------------------
# ConversationTurn — read-only access to individual turns
# ---------------------------------------------------------------------------

class ConversationTurnViewSet(OrgScopedQuerysetMixin, viewsets.ReadOnlyModelViewSet):
    """
    Read-only access to individual conversation turns.

    Endpoints:
      GET /api/category/conversation-turns/        — list all turns
      GET /api/category/conversation-turns/{id}/   — turn detail

    Filters (query params):
      - thread: filter by thread ID
      - role: filter by role (user / assistant)
      - strategy: filter by follow-up strategy
    """

    queryset = ConversationTurn.objects.all()
    serializer_class = ConversationTurnSerializer
    permission_classes = [IsAuthenticated]
    org_filter_path = 'thread__category__organization'

    def get_queryset(self):
        queryset = super().get_queryset()

        thread_id = self.request.query_params.get('thread')
        if thread_id:
            queryset = queryset.filter(thread_id=thread_id)

        role = self.request.query_params.get('role')
        if role:
            queryset = queryset.filter(role=role)

        strategy = self.request.query_params.get('strategy')
        if strategy:
            queryset = queryset.filter(strategy=strategy)

        return queryset.select_related('thread').order_by('thread', 'turn_number')


# ---------------------------------------------------------------------------
# Public Dashboard Views (no auth required)
# ---------------------------------------------------------------------------

class CategoryDashboardView(views.APIView):
    """GET /api/category/dashboard/ — aggregate stats across all subcategories."""
    permission_classes = [AllowAny]

    def get(self, request):
        from django.db.models import Sum, Count
        from app.category.models import CitationInstance

        subs = CategoryProfile.objects.filter(level='subcategory', is_active=True)

        categories_data = []
        total_scans = 0
        total_brands = 0
        total_mentions = 0

        for sub in subs:
            scan_count = sub.scans.filter(status='completed').count()
            total_scans += scan_count
            latest = sub.scans.filter(status='completed').order_by('-created_at').first()

            cat_item = {
                'id': str(sub.pk),
                'name': sub.name,
                'display_name': sub.display_name or sub.name,
                'latest_scan': None,
                'scan_count': scan_count,
            }
            if latest:
                cat_item['latest_scan'] = {
                    'id': str(latest.pk),
                    'date': (latest.completed_at or latest.created_at).strftime('%Y-%m-%d'),
                    'brands_discovered': latest.brands_discovered,
                    'total_mentions': latest.total_mentions,
                    'cost': str(latest.estimated_cost),
                }
                total_brands += latest.brands_discovered
                total_mentions += latest.total_mentions

            categories_data.append(cat_item)

        total_citations = CitationInstance.objects.count()

        return Response({
            'total_scans': total_scans,
            'total_brands': total_brands,
            'total_mentions': total_mentions,
            'total_citations': total_citations,
            'categories': categories_data,
        })


class CategoryLeaderboardView(views.APIView):
    """GET /api/category/dashboard/<category_id>/leaderboard/"""
    permission_classes = [AllowAny]

    def get(self, request, category_id):
        category = get_object_or_404(CategoryProfile, pk=category_id)
        latest = category.scans.filter(status='completed').order_by('-created_at').first()
        if not latest:
            return Response({'error': 'No completed scans.'}, status=status.HTTP_404_NOT_FOUND)

        indices = CategoryBrandIndex.objects.filter(scan=latest).order_by('-mention_rate')

        brands = []
        for i, idx in enumerate(indices, 1):
            # Determine dominant sentiment from avg_sentiment_score
            if float(idx.avg_sentiment_score) > 0.2:
                sentiment = 'positive'
            elif float(idx.avg_sentiment_score) < -0.2:
                sentiment = 'negative'
            else:
                sentiment = 'neutral'

            brands.append({
                'rank': idx.rank or i,
                'brand_name': idx.brand_name,
                'mention_rate': float(idx.mention_rate),
                'share_of_voice': float(idx.share_of_voice),
                'sentiment': sentiment,
                'mention_count': idx.total_mentions,
                'first_mention_share': float(idx.first_mention_share),
                'avg_position': float(idx.avg_position),
            })

        return Response({
            'category': category.display_name or category.name,
            'scan_date': (latest.completed_at or latest.created_at).strftime('%Y-%m-%d'),
            'scan_id': str(latest.pk),
            'brands': brands,
        })


class CitationLandscapeView(views.APIView):
    """GET /api/category/dashboard/citations/"""
    permission_classes = [AllowAny]

    def get(self, request):
        from app.category.citation_service import get_source_landscape, generate_citation_insights

        category_id = request.query_params.get('category_id')
        landscape = get_source_landscape(category_id)
        insights_data = generate_citation_insights(category_id)

        # Flatten type_breakdown from dict to list
        type_breakdown = landscape.get('type_breakdown', {})
        type_list = [
            {'type': k, 'count': v['count'], 'pct': v['pct']}
            for k, v in type_breakdown.items()
        ]

        return Response({
            'total_citations': landscape.get('total_citations', 0),
            'unique_domains': landscape.get('unique_domains', 0),
            'type_breakdown': type_list,
            'top_domains': landscape.get('top_domains', []),
            'insights': insights_data.get('insights', []),
        })


class CitationCompareView(views.APIView):
    """GET /api/category/dashboard/citations/compare/"""
    permission_classes = [AllowAny]

    def get(self, request):
        from app.category.citation_service import get_category_citation_comparison
        return Response(get_category_citation_comparison())


class CitationBrandsView(views.APIView):
    """GET /api/category/dashboard/citations/brands/"""
    permission_classes = [AllowAny]

    def get(self, request):
        from app.category.citation_service import get_brand_citation_analysis
        category_id = request.query_params.get('category_id')
        return Response(get_brand_citation_analysis(category_id))
