from collections import defaultdict
from datetime import timedelta

from django.conf import settings
from django.utils import timezone

from app.intelligence.models import ResponseIntelligence, BrandMention
from app.sampling.models import SamplingPromptExecution
from .models import PromptVulnerability, NarrativeSnapshot, NarrativeShift, CompetitiveAlert


STAGE_WEIGHTS = getattr(settings, 'INFLUENCE_STAGE_WEIGHTS', {
    'awareness': 0.10,
    'consideration': 0.20,
    'comparison': 0.20,
    'trust / risk': 0.30,
    'conversion / choice': 0.20,
})


def _get_stage_weight(stage):
    """Look up stage weight by name (case-insensitive)."""
    if not stage:
        return 0.2
    name = stage.name.lower().strip()
    for key, val in STAGE_WEIGHTS.items():
        if key in name or name in key:
            return val
    return 0.2


def _severity_from_score(score):
    if score >= 0.7:
        return 'critical'
    if score >= 0.4:
        return 'high'
    if score >= 0.2:
        return 'medium'
    return 'low'


class VulnerabilityAnalysisService:

    @staticmethod
    def analyze_run(sampling_run, brand):
        """Analyze a sampling run for prompt vulnerabilities."""
        # Clear previous results for this run+brand
        PromptVulnerability.objects.filter(sampling_run=sampling_run, brand=brand).delete()

        executions = SamplingPromptExecution.objects.filter(
            sampling_run=sampling_run, status='completed'
        ).select_related('prompt', 'prompt__dimension', 'prompt__dimension__stage')

        brand_names_lower = {n.lower() for n in brand.all_names}
        vulnerabilities = []

        for execution in executions:
            try:
                ri = execution.intelligence
            except ResponseIntelligence.DoesNotExist:
                continue

            prompt = execution.prompt
            dimension = prompt.dimension
            stage = dimension.stage if dimension else None
            dim_weight = float(dimension.weight) if dimension else 0.5
            stage_weight = _get_stage_weight(stage)
            impact = dim_weight * stage_weight

            mentions = ri.brand_mentions or []
            brand_mention = None
            competitor_mentions = []
            for m in mentions:
                if m.get('brand_name', '').lower() in brand_names_lower:
                    brand_mention = m
                else:
                    competitor_mentions.append(m)

            rec_order = ri.recommendation_order or []
            omissions = ri.omissions or []

            # Check omission
            brand_omitted = any(n.lower() in [o.lower() for o in omissions] for n in brand.all_names)
            if brand_omitted or (not brand_mention and mentions):
                top_comp = competitor_mentions[0]['brand_name'] if competitor_mentions else ''
                vulnerabilities.append(PromptVulnerability(
                    brand=brand, sampling_run=sampling_run, prompt=prompt,
                    vulnerability_type='omission', severity=_severity_from_score(impact),
                    winning_competitor=top_comp, dimension=dimension, stage=stage,
                    detail=f"Brand '{brand.name}' was omitted from the response.",
                    business_impact_score=impact,
                    evidence={'brand_mentioned': False, 'competitors_mentioned': [m['brand_name'] for m in competitor_mentions]},
                ))

            if not brand_mention:
                continue

            brand_sentiment = brand_mention.get('sentiment', 'neutral')

            # Negative framing
            if brand_sentiment in ('negative', 'mixed'):
                positive_comps = [m for m in competitor_mentions if m.get('sentiment') == 'positive']
                if positive_comps:
                    winner = positive_comps[0]['brand_name']
                    vulnerabilities.append(PromptVulnerability(
                        brand=brand, sampling_run=sampling_run, prompt=prompt,
                        vulnerability_type='negative_framing', severity=_severity_from_score(impact),
                        winning_competitor=winner, dimension=dimension, stage=stage,
                        detail=f"Brand '{brand.name}' framed negatively while '{winner}' framed positively.",
                        business_impact_score=impact,
                        evidence={'brand_sentiment': brand_sentiment, 'competitor_sentiment': 'positive', 'competitor': winner},
                    ))

            # Competitor preferred
            rec_lower = [r.lower() for r in rec_order]
            brand_in_rec = None
            for i, r in enumerate(rec_lower):
                if r in brand_names_lower:
                    brand_in_rec = i
                    break

            if rec_order and brand_in_rec is None:
                # Brand not in recommendations at all but competitors are
                winner = rec_order[0] if rec_order else ''
                vulnerabilities.append(PromptVulnerability(
                    brand=brand, sampling_run=sampling_run, prompt=prompt,
                    vulnerability_type='competitor_preferred', severity=_severity_from_score(impact),
                    winning_competitor=winner, dimension=dimension, stage=stage,
                    detail=f"'{winner}' recommended over '{brand.name}' which was not in recommendations.",
                    business_impact_score=impact,
                    evidence={'recommendation_order': rec_order, 'brand_position': None},
                ))
            elif brand_in_rec is not None and brand_in_rec > 0:
                winner = rec_order[0]
                if winner.lower() not in brand_names_lower:
                    vulnerabilities.append(PromptVulnerability(
                        brand=brand, sampling_run=sampling_run, prompt=prompt,
                        vulnerability_type='competitor_preferred', severity=_severity_from_score(impact * 0.8),
                        winning_competitor=winner, dimension=dimension, stage=stage,
                        detail=f"'{winner}' recommended ahead of '{brand.name}' (position {brand_in_rec + 1}).",
                        business_impact_score=impact * 0.8,
                        evidence={'recommendation_order': rec_order, 'brand_position': brand_in_rec + 1},
                    ))

            # Low position
            if brand_in_rec is not None and brand_in_rec >= 3:
                vulnerabilities.append(PromptVulnerability(
                    brand=brand, sampling_run=sampling_run, prompt=prompt,
                    vulnerability_type='low_position', severity=_severity_from_score(impact * 0.6),
                    winning_competitor=rec_order[0] if rec_order else '', dimension=dimension, stage=stage,
                    detail=f"Brand '{brand.name}' ranked at position {brand_in_rec + 1} in recommendations.",
                    business_impact_score=impact * 0.6,
                    evidence={'recommendation_order': rec_order, 'brand_position': brand_in_rec + 1},
                ))

            # Feature gap
            brand_features = set(brand_mention.get('features_attributed', []))
            for comp in competitor_mentions:
                comp_features = set(comp.get('features_attributed', []))
                gap = comp_features - brand_features
                if gap:
                    vulnerabilities.append(PromptVulnerability(
                        brand=brand, sampling_run=sampling_run, prompt=prompt,
                        vulnerability_type='feature_gap', severity=_severity_from_score(impact * 0.5),
                        winning_competitor=comp['brand_name'], dimension=dimension, stage=stage,
                        detail=f"Competitor '{comp['brand_name']}' attributed features not given to '{brand.name}': {', '.join(list(gap)[:5])}.",
                        business_impact_score=impact * 0.5,
                        evidence={'brand_features': list(brand_features), 'competitor_features': list(comp_features), 'gap': list(gap)},
                    ))

        PromptVulnerability.objects.bulk_create(vulnerabilities)

        summary = {
            'total': len(vulnerabilities),
            'by_type': defaultdict(int),
            'by_severity': defaultdict(int),
        }
        for v in vulnerabilities:
            summary['by_type'][v.vulnerability_type] += 1
            summary['by_severity'][v.severity] += 1
        summary['by_type'] = dict(summary['by_type'])
        summary['by_severity'] = dict(summary['by_severity'])
        return summary


class NarrativeTrackingService:

    @staticmethod
    def create_snapshot(sampling_run, brand):
        """Create a narrative snapshot from a sampling run's intelligence data."""
        executions = SamplingPromptExecution.objects.filter(
            sampling_run=sampling_run, status='completed'
        )
        ri_ids = ResponseIntelligence.objects.filter(
            sampling_execution__in=executions
        ).values_list('id', flat=True)

        brand_mentions_qs = BrandMention.objects.filter(response_intelligence_id__in=ri_ids)

        # Aggregate sentiment
        sentiment_counts = {'positive': 0, 'negative': 0, 'neutral': 0}
        sov_totals = defaultdict(float)
        sov_count = 0
        feature_map = defaultdict(set)
        competitor_mention_counts = defaultdict(int)
        brand_names_lower = {n.lower() for n in brand.all_names}

        ri_list = ResponseIntelligence.objects.filter(id__in=ri_ids)
        for ri in ri_list:
            for bname, pct in (ri.share_of_voice or {}).items():
                sov_totals[bname] += pct
            sov_count += 1

        for bm in brand_mentions_qs:
            is_target = bm.brand_name.lower() in brand_names_lower
            if is_target:
                s = bm.sentiment
                if s in ('positive', 'negative', 'neutral'):
                    sentiment_counts[s] += 1
                elif s == 'mixed':
                    sentiment_counts['positive'] += 0.5
                    sentiment_counts['negative'] += 0.5
            else:
                competitor_mention_counts[bm.brand_name] += bm.mention_count

            for feat in (bm.features_attributed or []):
                feature_map[bm.brand_name].add(feat)

        total_sent = sum(sentiment_counts.values()) or 1
        sentiment_dist = {k: round(v / total_sent, 3) for k, v in sentiment_counts.items()}

        sov = {}
        if sov_count > 0:
            sov = {k: round(v / sov_count, 2) for k, v in sov_totals.items()}

        top_competitors = sorted(competitor_mention_counts.items(), key=lambda x: -x[1])
        top_competitors_list = [{'name': n, 'mentions': c} for n, c in top_competitors[:10]]

        top_features = {k: list(v) for k, v in feature_map.items()}

        # Themes from feature patterns
        themes = []
        brand_features = feature_map.get(brand.name, set())
        for feat in list(brand_features)[:10]:
            themes.append({'theme': feat, 'strength': 1.0, 'description': f"Brand associated with '{feat}'"})

        # Brand positioning
        brand_sov = sov.get(brand.name, 0)
        positioning = {
            'position': 'leader' if brand_sov > 30 else ('contender' if brand_sov > 15 else 'niche'),
            'strengths': list(brand_features)[:5],
            'weaknesses': [],
        }

        snapshot_date = (sampling_run.completed_at or sampling_run.created_at or timezone.now()).date()

        snapshot = NarrativeSnapshot.objects.create(
            brand=brand,
            sampling_run=sampling_run,
            snapshot_date=snapshot_date,
            themes=themes,
            brand_positioning=positioning,
            sentiment_distribution=sentiment_dist,
            share_of_voice=sov,
            top_features=top_features,
            top_competitors=top_competitors_list,
        )
        return snapshot

    @staticmethod
    def detect_shifts(brand, current_snapshot):
        """Detect narrative shifts between current and previous snapshot."""
        previous = NarrativeSnapshot.objects.filter(
            brand=brand, snapshot_date__lt=current_snapshot.snapshot_date
        ).first()

        if not previous:
            return []

        shifts = []

        # SOV changes
        prev_sov = previous.share_of_voice or {}
        curr_sov = current_snapshot.share_of_voice or {}
        all_brands = set(list(prev_sov.keys()) + list(curr_sov.keys()))
        for b in all_brands:
            old = prev_sov.get(b, 0)
            new = curr_sov.get(b, 0)
            diff = new - old
            if abs(diff) > 5:
                direction = 'positive' if (b.lower() in {n.lower() for n in brand.all_names} and diff > 0) or (b.lower() not in {n.lower() for n in brand.all_names} and diff < 0) else 'negative' if diff != 0 else 'neutral'
                shifts.append(NarrativeShift(
                    brand=brand, from_snapshot=previous, to_snapshot=current_snapshot,
                    shift_type='sov_change', description=f"SOV for '{b}' changed from {old}% to {new}% ({diff:+.1f}%)",
                    magnitude=min(abs(diff) / 50, 1.0), direction=direction,
                    details={'brand_name': b, 'old': old, 'new': new, 'diff': diff},
                ))

        # Sentiment shift
        prev_sent = previous.sentiment_distribution or {}
        curr_sent = current_snapshot.sentiment_distribution or {}
        for key in ('positive', 'negative', 'neutral'):
            old = prev_sent.get(key, 0)
            new = curr_sent.get(key, 0)
            diff = new - old
            if abs(diff) > 0.1:
                direction = 'positive' if (key == 'positive' and diff > 0) or (key == 'negative' and diff < 0) else 'negative'
                shifts.append(NarrativeShift(
                    brand=brand, from_snapshot=previous, to_snapshot=current_snapshot,
                    shift_type='sentiment_shift', description=f"{key.title()} sentiment changed from {old:.1%} to {new:.1%}",
                    magnitude=min(abs(diff), 1.0), direction=direction,
                    details={'sentiment_type': key, 'old': old, 'new': new},
                ))

        # Theme changes
        prev_themes = {t['theme'] for t in (previous.themes or [])}
        curr_themes = {t['theme'] for t in (current_snapshot.themes or [])}
        for theme in curr_themes - prev_themes:
            shifts.append(NarrativeShift(
                brand=brand, from_snapshot=previous, to_snapshot=current_snapshot,
                shift_type='new_theme', description=f"New theme emerged: '{theme}'",
                magnitude=0.5, direction='neutral',
                details={'theme': theme},
            ))
        for theme in prev_themes - curr_themes:
            shifts.append(NarrativeShift(
                brand=brand, from_snapshot=previous, to_snapshot=current_snapshot,
                shift_type='lost_theme', description=f"Theme disappeared: '{theme}'",
                magnitude=0.5, direction='negative',
                details={'theme': theme},
            ))

        # Position change
        prev_pos = (previous.brand_positioning or {}).get('position', '')
        curr_pos = (current_snapshot.brand_positioning or {}).get('position', '')
        if prev_pos and curr_pos and prev_pos != curr_pos:
            rank = {'leader': 3, 'contender': 2, 'niche': 1}
            direction = 'positive' if rank.get(curr_pos, 0) > rank.get(prev_pos, 0) else 'negative'
            shifts.append(NarrativeShift(
                brand=brand, from_snapshot=previous, to_snapshot=current_snapshot,
                shift_type='position_change', description=f"Position changed from '{prev_pos}' to '{curr_pos}'",
                magnitude=0.7, direction=direction,
                details={'old': prev_pos, 'new': curr_pos},
            ))

        NarrativeShift.objects.bulk_create(shifts)
        return shifts

    @staticmethod
    def get_narrative_timeline(brand, days=90):
        """Return snapshots and shifts for a brand within a date range."""
        cutoff = timezone.now().date() - timedelta(days=days)
        snapshots = NarrativeSnapshot.objects.filter(
            brand=brand, snapshot_date__gte=cutoff
        ).order_by('snapshot_date')

        snapshot_ids = list(snapshots.values_list('id', flat=True))
        shifts = NarrativeShift.objects.filter(
            brand=brand, from_snapshot_id__in=snapshot_ids, to_snapshot_id__in=snapshot_ids
        ).order_by('from_snapshot__snapshot_date')

        return {'snapshots': snapshots, 'shifts': shifts}


class AlertService:

    @staticmethod
    def generate_alerts(sampling_run, brand, current_snapshot, previous_snapshot=None):
        """Generate competitive alerts by comparing snapshots."""
        alerts = []
        brand_names_lower = {n.lower() for n in brand.all_names}

        if previous_snapshot:
            prev_sov = previous_snapshot.share_of_voice or {}
            curr_sov = current_snapshot.share_of_voice or {}

            # Brand SOV drop
            for name in brand.all_names:
                old = prev_sov.get(name, 0)
                new = curr_sov.get(name, 0)
                if old > 0:
                    pct_change = ((new - old) / old) * 100
                    if pct_change <= -10:
                        severity = 'critical' if pct_change <= -20 else 'warning'
                        alerts.append(CompetitiveAlert(
                            brand=brand, alert_type='sov_drop', severity=severity,
                            title=f"Brand SOV dropped {abs(pct_change):.0f}%",
                            description=f"Share of voice for '{name}' dropped from {old:.1f}% to {new:.1f}%.",
                            metric_before=old, metric_after=new, metric_change=pct_change,
                            sampling_run=sampling_run,
                        ))

            # Competitor SOV spike
            for comp_name, new_val in curr_sov.items():
                if comp_name.lower() in brand_names_lower:
                    continue
                old_val = prev_sov.get(comp_name, 0)
                if old_val > 0:
                    pct_change = ((new_val - old_val) / old_val) * 100
                    if pct_change >= 15:
                        alerts.append(CompetitiveAlert(
                            brand=brand, alert_type='sov_spike', severity='warning',
                            title=f"Competitor '{comp_name}' SOV spiked {pct_change:.0f}%",
                            description=f"'{comp_name}' SOV went from {old_val:.1f}% to {new_val:.1f}%.",
                            related_competitor=comp_name,
                            metric_before=old_val, metric_after=new_val, metric_change=pct_change,
                            sampling_run=sampling_run,
                        ))

            # New competitor
            prev_brands = set(prev_sov.keys())
            curr_brands = set(curr_sov.keys())
            for new_brand in curr_brands - prev_brands:
                if new_brand.lower() not in brand_names_lower:
                    alerts.append(CompetitiveAlert(
                        brand=brand, alert_type='new_competitor', severity='info',
                        title=f"New competitor appeared: '{new_brand}'",
                        description=f"'{new_brand}' appeared in AI responses with {curr_sov[new_brand]:.1f}% SOV.",
                        related_competitor=new_brand,
                        metric_after=curr_sov[new_brand],
                        sampling_run=sampling_run,
                    ))

            # Sentiment drop
            prev_sent = previous_snapshot.sentiment_distribution or {}
            curr_sent = current_snapshot.sentiment_distribution or {}
            old_pos = prev_sent.get('positive', 0)
            new_pos = curr_sent.get('positive', 0)
            if old_pos > 0:
                pct_change = ((new_pos - old_pos) / old_pos) * 100
                if pct_change <= -15:
                    alerts.append(CompetitiveAlert(
                        brand=brand, alert_type='sentiment_drop', severity='warning',
                        title=f"Brand sentiment dropped {abs(pct_change):.0f}%",
                        description=f"Positive sentiment ratio dropped from {old_pos:.1%} to {new_pos:.1%}.",
                        metric_before=old_pos, metric_after=new_pos, metric_change=pct_change,
                        sampling_run=sampling_run,
                    ))

        # Critical vulnerabilities
        critical_vulns = PromptVulnerability.objects.filter(
            sampling_run=sampling_run, brand=brand, severity='critical'
        ).count()
        if critical_vulns > 0:
            alerts.append(CompetitiveAlert(
                brand=brand, alert_type='vulnerability_critical', severity='critical',
                title=f"{critical_vulns} critical vulnerabilities found",
                description=f"Found {critical_vulns} critical prompt vulnerabilities in this sampling run.",
                metric_after=critical_vulns,
                sampling_run=sampling_run,
            ))

        CompetitiveAlert.objects.bulk_create(alerts)
        return alerts

    @staticmethod
    def get_unread_alerts(brand):
        severity_order = {'critical': 0, 'warning': 1, 'info': 2}
        alerts = CompetitiveAlert.objects.filter(brand=brand, is_read=False, is_dismissed=False)
        return sorted(alerts, key=lambda a: (severity_order.get(a.severity, 9), -a.created_at.timestamp()))

    @staticmethod
    def mark_read(alert_id):
        CompetitiveAlert.objects.filter(id=alert_id).update(is_read=True)

    @staticmethod
    def dismiss(alert_id):
        CompetitiveAlert.objects.filter(id=alert_id).update(is_dismissed=True)
