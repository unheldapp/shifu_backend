"""
Layer 3 — Strategic Interpretation Service

Takes AGGREGATED Layer 1+2 data (across all responses in a sampling run)
and uses a single LLM call to interpret competitive positioning, narrative
themes, and strategic recommendations.
"""

import json
import logging
from collections import Counter, defaultdict
from typing import Any, Dict, List, Optional

from django.conf import settings
from openai import OpenAI

logger = logging.getLogger(__name__)


class StrategicAnalysisService:
    """
    Interprets aggregated response-intelligence data into competitive
    positioning insights via a single, well-prompted LLM call.
    """

    MODEL = "gpt-4o-mini"
    MAX_COMPLETION_TOKENS = 4000

    STRATEGIC_SYSTEM_PROMPT = (
        "You are a senior competitive intelligence analyst specializing in how "
        "AI systems (ChatGPT, Gemini, Perplexity, etc.) represent and recommend "
        "brands.\n\n"
        "You will receive aggregated data from many AI responses about brands in "
        "a specific market. Your job is to interpret the DATA — not speculate "
        "beyond it.\n\n"
        "RULES:\n"
        "1. Ground every insight in the numbers provided.\n"
        "2. Be specific: cite percentages, counts, and brand names.\n"
        "3. Identify narrative THEMES that AI models consistently use.\n"
        "4. Assess each brand's competitive position relative to others.\n"
        "5. Provide actionable recommendations for the target brand.\n"
        "6. Return ONLY valid JSON — no markdown, no commentary outside JSON.\n"
    )

    STRATEGIC_USER_TEMPLATE = (
        "Analyze the following aggregated AI response intelligence data.\n"
        "The target brand (our client) is: {target_brand}\n\n"
        "=== AGGREGATED DATA ===\n"
        "{data_json}\n"
        "=== END DATA ===\n\n"
        "Return a JSON object with exactly these keys:\n"
        '{{\n'
        '  "narrative_themes": [\n'
        '    {{"theme": "short-label", "description": "1-2 sentence explanation", "strength": 0.0-1.0}}\n'
        '  ],\n'
        '  "competitive_positioning": {{\n'
        '    "BrandName": {{\n'
        '      "position": "established leader | strong contender | emerging challenger | niche player | absent",\n'
        '      "strengths": ["..."],\n'
        '      "vulnerabilities": ["..."],\n'
        '      "narrative": "1-2 sentence summary of how AI treats this brand"\n'
        '    }}\n'
        '  }},\n'
        '  "strategic_insights": ["insight 1", "insight 2", ...],\n'
        '  "recommendations": ["recommendation 1", "recommendation 2", ...]\n'
        '}}\n\n'
        "Include competitive_positioning for EVERY brand in the data, "
        "especially the target brand. Provide 3-6 strategic insights and "
        "3-5 recommendations focused on the target brand."
    )

    COMPARISON_SYSTEM_PROMPT = (
        "You are a competitive intelligence analyst comparing two snapshots "
        "of AI brand perception data (current vs previous period).\n\n"
        "RULES:\n"
        "1. Identify changes in share of voice, sentiment, and feature associations.\n"
        "2. Flag any brand whose position shifted significantly.\n"
        "3. Be specific with numbers: 'up 5pp' not 'increased'.\n"
        "4. Return ONLY valid JSON.\n"
    )

    COMPARISON_USER_TEMPLATE = (
        "Compare these two snapshots of AI response intelligence.\n\n"
        "=== PREVIOUS PERIOD ===\n{previous_json}\n=== END PREVIOUS ===\n\n"
        "=== CURRENT PERIOD ===\n{current_json}\n=== END CURRENT ===\n\n"
        "Return JSON:\n"
        '{{\n'
        '  "share_of_voice_trends": {{"BrandName": "up|down|stable (delta)", ...}},\n'
        '  "sentiment_shifts": {{"BrandName": "description of change", ...}},\n'
        '  "new_feature_associations": {{"BrandName": ["feature1", ...], ...}},\n'
        '  "lost_feature_associations": {{"BrandName": ["feature1", ...], ...}},\n'
        '  "position_changes": {{"BrandName": "old_position → new_position", ...}},\n'
        '  "summary": "2-3 sentence executive summary of key changes"\n'
        '}}'
    )

    # ── Init ──────────────────────────────────────────────────────────────

    def __init__(self):
        self._client: Optional[OpenAI] = None

    @property
    def client(self) -> OpenAI:
        """Lazy-initialised, reused OpenAI client."""
        if self._client is None:
            self._client = OpenAI(
                api_key=settings.OPENAI_API_KEY,
                base_url=(
                    settings.OPENAI_BASE_URL
                    if settings.OPENAI_BASE_URL != "https://api.openai.com/v1"
                    else None
                ),
            )
        return self._client

    # ── LLM helpers ───────────────────────────────────────────────────────

    def _chat(self, system: str, user: str) -> dict:
        """Single LLM call returning parsed JSON."""
        response = self.client.chat.completions.create(
            model=self.MODEL,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            max_completion_tokens=self.MAX_COMPLETION_TOKENS,
            response_format={"type": "json_object"},
        )
        content = response.choices[0].message.content
        if not content or not content.strip():
            raise ValueError(
                f"Empty LLM response (finish_reason="
                f"{response.choices[0].finish_reason})"
            )
        return self._parse_json(content.strip())

    @staticmethod
    def _parse_json(text: str) -> dict:
        """Robust JSON parsing with fallbacks."""
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            pass
        # Strip markdown fences
        if text.startswith("```"):
            lines = text.split("\n")
            end = len(lines)
            for i in range(len(lines) - 1, 0, -1):
                if lines[i].strip() == "```":
                    end = i
                    break
            try:
                return json.loads("\n".join(lines[1:end]))
            except json.JSONDecodeError:
                pass
        # Extract first balanced {}
        start = text.find("{")
        if start != -1:
            depth = 0
            for i in range(start, len(text)):
                if text[i] == "{":
                    depth += 1
                elif text[i] == "}":
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(text[start : i + 1])
                        except json.JSONDecodeError:
                            break
        raise ValueError(f"Cannot parse JSON: {text[:200]}…")

    # ── Public API ────────────────────────────────────────────────────────

    def analyze_sampling_run(
        self, sampling_run_id: str, aggregated_data: dict
    ) -> dict:
        """
        Interpret aggregated Layer 1+2 data into strategic insights
        via a single LLM call.

        Returns dict with: narrative_themes, competitive_positioning,
        strategic_insights, recommendations, week_over_week.
        """
        target = aggregated_data.get("target_brand", "Unknown")
        user_prompt = self.STRATEGIC_USER_TEMPLATE.format(
            target_brand=target,
            data_json=json.dumps(aggregated_data, indent=2, default=str),
        )

        logger.info(
            "Layer 3 strategic analysis for run %s (target=%s)",
            sampling_run_id,
            target,
        )

        result = self._chat(self.STRATEGIC_SYSTEM_PROMPT, user_prompt)

        # Ensure expected keys
        result.setdefault("narrative_themes", [])
        result.setdefault("competitive_positioning", {})
        result.setdefault("strategic_insights", [])
        result.setdefault("recommendations", [])
        result["week_over_week"] = None  # populated via compare_snapshots

        return result

    def compare_snapshots(
        self, current_data: dict, previous_data: dict
    ) -> dict:
        """
        Compare two aggregated snapshots and return week-over-week changes
        via a single LLM call.
        """
        user_prompt = self.COMPARISON_USER_TEMPLATE.format(
            previous_json=json.dumps(previous_data, indent=2, default=str),
            current_json=json.dumps(current_data, indent=2, default=str),
        )

        result = self._chat(self.COMPARISON_SYSTEM_PROMPT, user_prompt)

        result.setdefault("share_of_voice_trends", {})
        result.setdefault("sentiment_shifts", {})
        result.setdefault("new_feature_associations", {})
        result.setdefault("lost_feature_associations", {})
        result.setdefault("position_changes", {})
        result.setdefault("summary", "")

        return result

    # ── Deterministic aggregation ─────────────────────────────────────────

    def aggregate_layer12_data(
        self, response_intelligences: list, target_brand: str = ""
    ) -> dict:
        """
        Aggregate a list of ResponseIntelligence records (or dicts) into
        the structure expected by analyze_sampling_run.

        Each item should have at minimum:
          - brands_mentioned: list[dict] with keys name, sentiment
                              (positive/negative/neutral float), features (list[str])
          - share_of_voice: dict[str, float]  (brand -> fraction)
          - recommended_brands: list[str]  (ordered — first = top recommendation)

        Works with Django model instances (attribute access) or plain dicts.
        """
        total = len(response_intelligences)
        if total == 0:
            return {
                "target_brand": target_brand,
                "total_responses": 0,
                "brand_mention_counts": {},
                "avg_share_of_voice": {},
                "avg_sentiment": {},
                "top_features_per_brand": {},
                "recommendation_rate": {},
                "omission_rate": {},
                "competitor_co_occurrences": [],
            }

        mention_counts: Counter = Counter()
        sov_sums: Dict[str, float] = defaultdict(float)
        sov_counts: Dict[str, int] = defaultdict(int)
        sentiment_sums: Dict[str, Dict[str, float]] = defaultdict(
            lambda: defaultdict(float)
        )
        sentiment_counts: Dict[str, int] = defaultdict(int)
        features_per_brand: Dict[str, Counter] = defaultdict(Counter)
        recommendation_counts: Counter = Counter()
        all_brands_seen: set = set()
        co_occurrence_counts: Counter = Counter()

        for item in response_intelligences:
            _get = (
                (lambda k, d=None: item.get(k, d))
                if isinstance(item, dict)
                else (lambda k, d=None: getattr(item, k, d))
            )

            # --- brands_mentioned ---
            brands_mentioned = _get("brands_mentioned") or []
            if isinstance(brands_mentioned, str):
                try:
                    brands_mentioned = json.loads(brands_mentioned)
                except (json.JSONDecodeError, TypeError):
                    brands_mentioned = []

            response_brand_names: list = []
            for bm in brands_mentioned:
                if isinstance(bm, dict):
                    name = bm.get("name", "")
                elif isinstance(bm, str):
                    name = bm
                else:
                    continue
                if not name:
                    continue
                response_brand_names.append(name)
                mention_counts[name] += 1
                all_brands_seen.add(name)

                # sentiment
                if isinstance(bm, dict):
                    for key in ("positive", "negative", "neutral"):
                        val = bm.get("sentiment", {}).get(key) if isinstance(bm.get("sentiment"), dict) else None
                        if val is not None:
                            sentiment_sums[name][key] += float(val)
                    sentiment_counts[name] += 1

                    # features
                    feats = bm.get("features") or []
                    if isinstance(feats, list):
                        features_per_brand[name].update(feats)

            # --- co-occurrences ---
            sorted_names = sorted(set(response_brand_names))
            for i in range(len(sorted_names)):
                for j in range(i + 1, len(sorted_names)):
                    co_occurrence_counts[(sorted_names[i], sorted_names[j])] += 1

            # --- share_of_voice ---
            sov = _get("share_of_voice") or {}
            if isinstance(sov, str):
                try:
                    sov = json.loads(sov)
                except (json.JSONDecodeError, TypeError):
                    sov = {}
            if isinstance(sov, dict):
                for brand_name, val in sov.items():
                    try:
                        sov_sums[brand_name] += float(val)
                        sov_counts[brand_name] += 1
                        all_brands_seen.add(brand_name)
                    except (ValueError, TypeError):
                        pass

            # --- recommended_brands (top 3 count) ---
            recs = _get("recommended_brands") or []
            if isinstance(recs, str):
                try:
                    recs = json.loads(recs)
                except (json.JSONDecodeError, TypeError):
                    recs = []
            if isinstance(recs, list):
                for brand_name in recs[:3]:
                    if isinstance(brand_name, str) and brand_name:
                        recommendation_counts[brand_name] += 1
                        all_brands_seen.add(brand_name)

        # --- Build output ---
        avg_sov = {
            b: round(sov_sums[b] / sov_counts[b], 4) if sov_counts[b] else 0.0
            for b in all_brands_seen
            if b in sov_sums
        }

        avg_sentiment: Dict[str, dict] = {}
        for b in all_brands_seen:
            if sentiment_counts.get(b, 0) > 0:
                n = sentiment_counts[b]
                avg_sentiment[b] = {
                    k: round(sentiment_sums[b][k] / n, 4)
                    for k in ("positive", "negative", "neutral")
                    if k in sentiment_sums[b]
                }

        top_features: Dict[str, list] = {}
        for b, ctr in features_per_brand.items():
            top_features[b] = [f for f, _ in ctr.most_common(10)]

        recommendation_rate = {
            b: round(recommendation_counts[b] / total, 4)
            for b in all_brands_seen
            if recommendation_counts[b]
        }

        omission_rate: Dict[str, float] = {}
        for b in all_brands_seen:
            omission_rate[b] = round(1.0 - (mention_counts.get(b, 0) / total), 4)

        co_occurrences = [
            [b1, b2, count]
            for (b1, b2), count in co_occurrence_counts.most_common(20)
        ]

        return {
            "target_brand": target_brand,
            "total_responses": total,
            "brand_mention_counts": dict(mention_counts.most_common()),
            "avg_share_of_voice": avg_sov,
            "avg_sentiment": avg_sentiment,
            "top_features_per_brand": top_features,
            "recommendation_rate": recommendation_rate,
            "omission_rate": omission_rate,
            "competitor_co_occurrences": co_occurrences,
        }
