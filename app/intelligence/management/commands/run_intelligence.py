"""
Management command to run the full Response Intelligence pipeline
(Layer 1+2 + Layer 3) on a sampling run.

Usage:
    python manage.py run_intelligence --sampling-run-id <uuid>
"""

import json
import uuid

from django.core.management.base import BaseCommand, CommandError

from app.sampling.models import SamplingRun


class Command(BaseCommand):
    help = "Run Response Intelligence pipeline (Layer 1+2 + Layer 3) on a sampling run"

    def add_arguments(self, parser):
        parser.add_argument(
            "--sampling-run-id",
            type=str,
            required=True,
            help="UUID of the sampling run to analyze",
        )
        parser.add_argument(
            "--skip-layer12",
            action="store_true",
            help="Skip Layer 1+2 processing (use existing ResponseIntelligence records)",
        )
        parser.add_argument(
            "--verbose",
            action="store_true",
            help="Print detailed progress",
        )

    def handle(self, *args, **options):
        run_id = options["sampling_run_id"]
        verbose = options["verbose"]
        skip_layer12 = options["skip_layer12"]

        # Validate UUID
        try:
            run_uuid = uuid.UUID(run_id)
        except ValueError:
            raise CommandError(f"Invalid UUID: {run_id}")

        # Fetch sampling run
        try:
            sampling_run = SamplingRun.objects.select_related(
                "decision_space", "decision_space__brand"
            ).get(id=run_uuid)
        except SamplingRun.DoesNotExist:
            raise CommandError(f"SamplingRun not found: {run_id}")

        target_brand = sampling_run.decision_space.brand.name
        self.stdout.write(
            f"\n{'=' * 60}\n"
            f"Response Intelligence Pipeline\n"
            f"Run: {run_id}\n"
            f"Brand: {target_brand}\n"
            f"{'=' * 60}\n"
        )

        # ── Layer 1+2: per-response analysis ──────────────────────────
        response_intelligences = []

        if not skip_layer12:
            try:
                from app.intelligence.services import ResponseIntelligenceService
            except ImportError as e:
                self.stderr.write(
                    self.style.WARNING(
                        f"\n⚠️  Cannot import ResponseIntelligenceService: {e}\n"
                        f"   Layer 1+2 service (app/intelligence/services.py) may not exist yet.\n"
                        f"   Use --skip-layer12 to run only Layer 3 on existing data.\n"
                    )
                )
                raise CommandError(
                    "Layer 1+2 service not available. "
                    "Run with --skip-layer12 if ResponseIntelligence records already exist."
                )

            self.stdout.write("\n📡 Running Layer 1+2 (per-response analysis)...")
            svc = ResponseIntelligenceService()
            try:
                response_intelligences = svc.process_sampling_run(
                    sampling_run=sampling_run
                )
                self.stdout.write(
                    self.style.SUCCESS(
                        f"   ✅ Layer 1+2 complete: {len(response_intelligences)} responses processed"
                    )
                )
            except Exception as e:
                raise CommandError(f"Layer 1+2 failed: {e}")
        else:
            self.stdout.write("\n⏭️  Skipping Layer 1+2 (--skip-layer12)")

        # ── Load existing ResponseIntelligence if skipped or supplement ─
        if not response_intelligences:
            try:
                from app.intelligence.models import ResponseIntelligence

                qs = ResponseIntelligence.objects.filter(
                    sampling_execution__sampling_run_id=run_uuid
                )
                response_intelligences = list(qs.values())
                self.stdout.write(
                    f"   Loaded {len(response_intelligences)} existing ResponseIntelligence records"
                )
            except ImportError:
                self.stderr.write(
                    self.style.WARNING(
                        "   ⚠️  ResponseIntelligence model not available yet. "
                        "Cannot load existing records."
                    )
                )
            except Exception as e:
                self.stderr.write(
                    self.style.WARNING(f"   ⚠️  Could not load records: {e}")
                )

        if not response_intelligences:
            raise CommandError(
                "No response intelligence data available. "
                "Run without --skip-layer12 once Layer 1+2 service is ready."
            )

        # ── Layer 3: strategic analysis ───────────────────────────────
        from app.intelligence.layer3_service import StrategicAnalysisService

        self.stdout.write("\n🧠 Running Layer 3 (strategic interpretation)...")

        l3 = StrategicAnalysisService()

        # Aggregate
        aggregated = l3.aggregate_layer12_data(
            response_intelligences, target_brand=target_brand
        )
        if verbose:
            self.stdout.write(
                f"   Aggregated data: {len(aggregated.get('brand_mention_counts', {}))} brands, "
                f"{aggregated['total_responses']} responses"
            )

        # Analyze
        strategic = l3.analyze_sampling_run(str(run_uuid), aggregated)
        self.stdout.write(self.style.SUCCESS("   ✅ Layer 3 analysis complete"))

        # ── Save CompetitiveSnapshot ──────────────────────────────────
        snapshot_saved = False
        try:
            from app.intelligence.models import CompetitiveSnapshot

            snapshot, created = CompetitiveSnapshot.objects.update_or_create(
                sampling_run=sampling_run,
                defaults={
                    "brand": sampling_run.decision_space.brand,
                    "aggregated_data": aggregated,
                    "narrative_themes": strategic.get("narrative_themes", []),
                    "competitive_positioning": strategic.get(
                        "competitive_positioning", {}
                    ),
                    "strategic_insights": strategic.get("strategic_insights", []),
                    "recommendations": strategic.get("recommendations", []),
                    "week_over_week": strategic.get("week_over_week"),
                    "raw_analysis": strategic,
                },
            )
            action = "Created" if created else "Updated"
            self.stdout.write(
                self.style.SUCCESS(f"   ✅ {action} CompetitiveSnapshot {snapshot.pk}")
            )
            snapshot_saved = True
        except ImportError:
            self.stderr.write(
                self.style.WARNING(
                    "   ⚠️  CompetitiveSnapshot model not available yet. "
                    "Printing results instead."
                )
            )
        except Exception as e:
            self.stderr.write(
                self.style.WARNING(
                    f"   ⚠️  Could not save CompetitiveSnapshot: {e}. "
                    f"Printing results instead."
                )
            )

        # ── Summary ───────────────────────────────────────────────────
        self.stdout.write(f"\n{'=' * 60}")
        self.stdout.write("📊 STRATEGIC ANALYSIS SUMMARY")
        self.stdout.write(f"{'=' * 60}\n")

        themes = strategic.get("narrative_themes", [])
        if themes:
            self.stdout.write("🎭 Narrative Themes:")
            for t in themes:
                strength = t.get("strength", "?")
                self.stdout.write(f"   • {t.get('theme', '?')} ({strength}) — {t.get('description', '')}")

        self.stdout.write("")
        positioning = strategic.get("competitive_positioning", {})
        if positioning:
            self.stdout.write("🏆 Competitive Positioning:")
            for brand, info in positioning.items():
                pos = info.get("position", "?") if isinstance(info, dict) else "?"
                self.stdout.write(f"   • {brand}: {pos}")

        insights = strategic.get("strategic_insights", [])
        if insights:
            self.stdout.write("\n💡 Strategic Insights:")
            for i, insight in enumerate(insights, 1):
                self.stdout.write(f"   {i}. {insight}")

        recs = strategic.get("recommendations", [])
        if recs:
            self.stdout.write("\n🎯 Recommendations:")
            for rec in recs:
                self.stdout.write(f"   → {rec}")

        self.stdout.write(f"\n{'=' * 60}")
        status = "✅ Saved" if snapshot_saved else "⚠️  Not saved (model unavailable)"
        self.stdout.write(f"CompetitiveSnapshot: {status}")
        self.stdout.write(f"{'=' * 60}\n")
