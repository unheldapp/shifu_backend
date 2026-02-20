"""
Neo4j Knowledge Graph Service for the Category Intelligence Engine.

Manages a category-level knowledge graph in Neo4j, storing brand entities,
their attributes (ingredients, features, trust signals, etc.), and the
relationships between them. Provides centrality, dominance, competitive
adjacency, and drift-detection queries.

Connection details are read from environment variables (via Django settings)
and the driver is initialized lazily so that import never fails even when
Neo4j is unavailable.
"""
import logging
import os
from contextlib import contextmanager
from datetime import datetime, timezone as _tz
from typing import Optional

from django.conf import settings

logger = logging.getLogger(__name__)

# ── Configuration ────────────────────────────────────────────────────────────
# Use Django settings to avoid hardcoded localhost references

NEO4J_URI = settings.NEO4J_URI
NEO4J_USER = settings.NEO4J_USER
NEO4J_PASSWORD = settings.NEO4J_PASSWORD
NEO4J_DATABASE = settings.NEO4J_DATABASE

# Valid node labels that can be used with the generic upsert_entity method.
VALID_ENTITY_TYPES = frozenset({
    'Ingredient', 'Problem', 'Feature', 'TrustSignal', 'Adjective', 'Publisher',
})

# Valid relationship types from Brand to entity nodes.
VALID_RELATIONSHIPS = frozenset({
    'ASSOCIATED_WITH',   # Brand → Ingredient
    'DESCRIBED_AS',      # Brand → Adjective
    'RECOMMENDED_FOR',   # Brand → Problem
    'HAS_FEATURE',       # Brand → Feature
    'ENDORSED_BY',       # Brand → TrustSignal
    'CITED_BY',          # Brand → Publisher
})

# Relationship-to-entity-type mapping for convenience.
RELATIONSHIP_ENTITY_MAP = {
    'ASSOCIATED_WITH': 'Ingredient',
    'DESCRIBED_AS': 'Adjective',
    'RECOMMENDED_FOR': 'Problem',
    'HAS_FEATURE': 'Feature',
    'ENDORSED_BY': 'TrustSignal',
    'CITED_BY': 'Publisher',
}

# Reverse: entity type → default relationship
ENTITY_RELATIONSHIP_MAP = {v: k for k, v in RELATIONSHIP_ENTITY_MAP.items()}


class Neo4jService:
    """
    Manages the category-level knowledge graph in Neo4j.

    Usage::

        svc = Neo4jService()
        svc.upsert_brand("CeraVe", category_id=1)
        svc.add_brand_entity_edge("CeraVe", "Ingredient", "ceramides",
                                   "ASSOCIATED_WITH", category_id=1, scan_id="scan-001")
        results = svc.compute_brand_centrality(category_id=1)
        svc.close()

    The driver is created lazily on first use. If Neo4j is unreachable, methods
    log a warning and return safe empty values rather than raising.
    """

    def __init__(self):
        """Initialize Neo4j service. Driver creation is deferred."""
        self._driver = None

    # ── Driver lifecycle ─────────────────────────────────────────────────

    @property
    def driver(self):
        """Lazy Neo4j driver initialization."""
        if self._driver is None:
            try:
                from neo4j import GraphDatabase
                self._driver = GraphDatabase.driver(
                    NEO4J_URI,
                    auth=(NEO4J_USER, NEO4J_PASSWORD),
                    max_connection_lifetime=3600,
                    max_connection_pool_size=50,
                )
                # Verify connectivity on first access
                self._driver.verify_connectivity()
                logger.info("Neo4j driver connected to %s", NEO4J_URI)
            except Exception as exc:
                logger.warning(
                    "Failed to initialise Neo4j driver (%s). "
                    "Graph features will be unavailable.",
                    exc,
                )
                self._driver = None
                raise
        return self._driver

    @property
    def _available(self) -> bool:
        """Return True if the driver is connected or can connect."""
        try:
            _ = self.driver
            return True
        except Exception:
            return False

    def close(self):
        """Close the driver connection if open."""
        if self._driver is not None:
            try:
                self._driver.close()
                logger.info("Neo4j driver closed.")
            except Exception as exc:
                logger.warning("Error closing Neo4j driver: %s", exc)
            finally:
                self._driver = None

    def __del__(self):
        """Ensure driver is closed on garbage collection."""
        self.close()

    @contextmanager
    def _session(self):
        """
        Yield a Neo4j session for the configured database.

        If the driver is unavailable the context yields ``None`` and callers
        must handle that (the ``_safe_*`` helpers do this automatically).
        """
        if not self._available:
            yield None
            return
        session = self.driver.session(database=NEO4J_DATABASE)
        try:
            yield session
        finally:
            session.close()

    # ── Helpers ──────────────────────────────────────────────────────────

    @staticmethod
    def _now_iso() -> str:
        """Return the current UTC timestamp as an ISO-8601 string."""
        return datetime.now(_tz.utc).isoformat()

    def _safe_read(self, query: str, parameters: dict = None, transform=None):
        """
        Execute a read transaction, returning transformed results.

        *transform* receives a ``neo4j.Result`` and should return the desired
        value.  If omitted, returns a list of record dicts.  On failure
        returns an empty list.
        """
        if transform is None:
            transform = lambda result: [dict(record) for record in result]
        with self._session() as session:
            if session is None:
                return []
            try:
                return session.execute_read(
                    lambda tx: transform(tx.run(query, parameters or {}))
                )
            except Exception as exc:
                logger.error("Neo4j read query failed: %s | query=%s", exc, query[:200])
                return []

    def _safe_write(self, query: str, parameters: dict = None, transform=None):
        """
        Execute a write transaction, returning transformed results.

        On failure returns ``None``.
        """
        default_transform = lambda result: result.consume()
        transform = transform or default_transform
        with self._session() as session:
            if session is None:
                return None
            try:
                return session.execute_write(
                    lambda tx: transform(tx.run(query, parameters or {}))
                )
            except Exception as exc:
                logger.error("Neo4j write query failed: %s | query=%s", exc, query[:200])
                return None

    # ── Index & Constraint Management ────────────────────────────────────

    def ensure_indexes(self):
        """
        Create indexes and constraints for performance.

        Called once during application startup or manually after schema changes.
        Idempotent — safe to call multiple times.
        """
        statements = [
            # Composite uniqueness constraints (name + category_id) on key node types
            "CREATE CONSTRAINT brand_unique IF NOT EXISTS "
            "FOR (b:Brand) REQUIRE (b.name, b.category_id) IS UNIQUE",

            "CREATE CONSTRAINT ingredient_unique IF NOT EXISTS "
            "FOR (n:Ingredient) REQUIRE (n.name, n.category_id) IS UNIQUE",

            "CREATE CONSTRAINT problem_unique IF NOT EXISTS "
            "FOR (n:Problem) REQUIRE (n.name, n.category_id) IS UNIQUE",

            "CREATE CONSTRAINT feature_unique IF NOT EXISTS "
            "FOR (n:Feature) REQUIRE (n.name, n.category_id) IS UNIQUE",

            "CREATE CONSTRAINT trust_signal_unique IF NOT EXISTS "
            "FOR (n:TrustSignal) REQUIRE (n.name, n.category_id) IS UNIQUE",

            "CREATE CONSTRAINT adjective_unique IF NOT EXISTS "
            "FOR (n:Adjective) REQUIRE (n.name, n.category_id) IS UNIQUE",

            "CREATE CONSTRAINT publisher_unique IF NOT EXISTS "
            "FOR (n:Publisher) REQUIRE (n.name, n.category_id) IS UNIQUE",

            "CREATE CONSTRAINT category_unique IF NOT EXISTS "
            "FOR (c:Category) REQUIRE c.id IS UNIQUE",

            # Indexes for frequent lookups
            "CREATE INDEX brand_category IF NOT EXISTS FOR (b:Brand) ON (b.category_id)",
            "CREATE INDEX ingredient_category IF NOT EXISTS FOR (n:Ingredient) ON (n.category_id)",
            "CREATE INDEX problem_category IF NOT EXISTS FOR (n:Problem) ON (n.category_id)",
            "CREATE INDEX feature_category IF NOT EXISTS FOR (n:Feature) ON (n.category_id)",
            "CREATE INDEX trust_signal_category IF NOT EXISTS FOR (n:TrustSignal) ON (n.category_id)",
            "CREATE INDEX adjective_category IF NOT EXISTS FOR (n:Adjective) ON (n.category_id)",
            "CREATE INDEX publisher_category IF NOT EXISTS FOR (n:Publisher) ON (n.category_id)",
        ]

        with self._session() as session:
            if session is None:
                logger.warning("Cannot create indexes — Neo4j unavailable.")
                return

            for stmt in statements:
                try:
                    session.run(stmt)
                except Exception as exc:
                    # Some editions of Neo4j do not support composite constraints.
                    # Log and continue so that the remaining indexes are still created.
                    logger.warning("Index/constraint creation skipped: %s (%s)", stmt[:80], exc)

        logger.info("Neo4j indexes and constraints ensured.")

    # ── Node Management ──────────────────────────────────────────────────

    def upsert_brand(self, name: str, category_id: int, properties: dict = None) -> dict:
        """
        Create or update a Brand node.

        Returns the node properties as a dict, or an empty dict on failure.
        """
        props = properties or {}
        now = self._now_iso()

        query = """
        MERGE (b:Brand {name: $name, category_id: $category_id})
        ON CREATE SET
            b.first_seen  = $now,
            b.last_seen   = $now,
            b.total_mentions = coalesce($total_mentions, 0)
        ON MATCH SET
            b.last_seen      = $now,
            b.total_mentions = CASE
                WHEN $total_mentions IS NOT NULL
                THEN $total_mentions
                ELSE b.total_mentions
            END
        SET b += $extra_props
        RETURN properties(b) AS props
        """

        # Separate known fields from arbitrary extras
        total_mentions = props.pop('total_mentions', None)
        extra_props = {k: v for k, v in props.items() if k not in ('name', 'category_id', 'first_seen', 'last_seen')}

        result = self._safe_write(
            query,
            {
                'name': name,
                'category_id': category_id,
                'now': now,
                'total_mentions': total_mentions,
                'extra_props': extra_props,
            },
            transform=lambda res: (list(res))[0]['props'] if res else {},
        )
        return result or {}

    def upsert_entity(self, entity_type: str, name: str, category_id: int,
                      properties: dict = None) -> dict:
        """
        Generic upsert for entity nodes.

        *entity_type* must be one of: Ingredient, Problem, Feature,
        TrustSignal, Adjective, Publisher.

        Returns the node properties as a dict.
        """
        if entity_type not in VALID_ENTITY_TYPES:
            raise ValueError(
                f"Invalid entity_type '{entity_type}'. "
                f"Must be one of {sorted(VALID_ENTITY_TYPES)}."
            )

        props = properties or {}
        now = self._now_iso()

        # Cypher does not allow parameterised labels, so we inject the validated
        # label directly — the allowlist check above ensures safety.
        query = f"""
        MERGE (n:{entity_type} {{name: $name, category_id: $category_id}})
        ON CREATE SET
            n.created_at = $now
        SET n.last_updated = $now,
            n += $extra_props
        RETURN properties(n) AS props
        """

        extra_props = {
            k: v for k, v in props.items()
            if k not in ('name', 'category_id', 'created_at', 'last_updated')
        }

        result = self._safe_write(
            query,
            {
                'name': name,
                'category_id': category_id,
                'now': now,
                'extra_props': extra_props,
            },
            transform=lambda res: (list(res))[0]['props'] if res else {},
        )
        return result or {}

    def upsert_category(self, category_id: int, name: str, industry: str) -> dict:
        """Create or update a Category node. Returns node properties."""
        now = self._now_iso()
        query = """
        MERGE (c:Category {id: $category_id})
        ON CREATE SET
            c.name     = $name,
            c.industry = $industry,
            c.created_at = $now
        ON MATCH SET
            c.name     = $name,
            c.industry = $industry,
            c.last_updated = $now
        RETURN properties(c) AS props
        """
        result = self._safe_write(
            query,
            {'category_id': category_id, 'name': name, 'industry': industry, 'now': now},
            transform=lambda res: (list(res))[0]['props'] if res else {},
        )
        return result or {}

    # ── Edge Management ──────────────────────────────────────────────────

    def add_brand_entity_edge(
        self,
        brand_name: str,
        entity_type: str,
        entity_name: str,
        relationship: str,
        category_id: int,
        scan_id: str,
        weight: float = 1.0,
    ) -> None:
        """
        Add or update an edge between a Brand and an entity node.

        If the edge already exists the ``observation_count`` is incremented
        and the ``weight`` is updated. Uses ``MERGE`` for idempotency.
        """
        if entity_type not in VALID_ENTITY_TYPES:
            raise ValueError(
                f"Invalid entity_type '{entity_type}'. "
                f"Must be one of {sorted(VALID_ENTITY_TYPES)}."
            )
        if relationship not in VALID_RELATIONSHIPS:
            raise ValueError(
                f"Invalid relationship '{relationship}'. "
                f"Must be one of {sorted(VALID_RELATIONSHIPS)}."
            )

        now = self._now_iso()

        # Ensure both endpoint nodes exist before creating the edge.
        # Label injection is safe because both values are validated above.
        query = f"""
        MERGE (b:Brand {{name: $brand_name, category_id: $category_id}})
        ON CREATE SET b.first_seen = $now, b.last_seen = $now, b.total_mentions = 0
        MERGE (e:{entity_type} {{name: $entity_name, category_id: $category_id}})
        ON CREATE SET e.created_at = $now
        MERGE (b)-[r:{relationship}]->(e)
        ON CREATE SET
            r.weight            = $weight,
            r.observation_count = 1,
            r.scan_id           = $scan_id,
            r.created_at        = $now,
            r.last_updated      = $now
        ON MATCH SET
            r.weight            = $weight,
            r.observation_count = r.observation_count + 1,
            r.scan_id           = $scan_id,
            r.last_updated      = $now
        """

        self._safe_write(query, {
            'brand_name': brand_name,
            'entity_name': entity_name,
            'category_id': category_id,
            'scan_id': scan_id,
            'weight': weight,
            'now': now,
        })

    def add_brand_co_occurrence(
        self,
        brand_a: str,
        brand_b: str,
        category_id: int,
        scan_id: str,
        co_occurrence_rate: float,
    ) -> None:
        """Add or update a CO_OCCURS_WITH edge between two brands."""
        # Alphabetical ordering ensures a single canonical edge direction.
        name_a, name_b = sorted([brand_a, brand_b])
        now = self._now_iso()

        query = """
        MERGE (a:Brand {name: $name_a, category_id: $category_id})
        ON CREATE SET a.first_seen = $now, a.last_seen = $now, a.total_mentions = 0
        MERGE (b:Brand {name: $name_b, category_id: $category_id})
        ON CREATE SET b.first_seen = $now, b.last_seen = $now, b.total_mentions = 0
        MERGE (a)-[r:CO_OCCURS_WITH]->(b)
        ON CREATE SET
            r.co_occurrence_rate = $rate,
            r.observation_count  = 1,
            r.scan_id            = $scan_id,
            r.created_at         = $now,
            r.last_updated       = $now
        ON MATCH SET
            r.co_occurrence_rate = $rate,
            r.observation_count  = r.observation_count + 1,
            r.scan_id            = $scan_id,
            r.last_updated       = $now
        """

        self._safe_write(query, {
            'name_a': name_a,
            'name_b': name_b,
            'category_id': category_id,
            'rate': co_occurrence_rate,
            'scan_id': scan_id,
            'now': now,
        })

    def add_brand_competition(
        self,
        brand_a: str,
        brand_b: str,
        category_id: int,
        scan_id: str,
        competition_score: float,
    ) -> None:
        """Add or update a COMPETES_WITH edge between two brands."""
        name_a, name_b = sorted([brand_a, brand_b])
        now = self._now_iso()

        query = """
        MERGE (a:Brand {name: $name_a, category_id: $category_id})
        ON CREATE SET a.first_seen = $now, a.last_seen = $now, a.total_mentions = 0
        MERGE (b:Brand {name: $name_b, category_id: $category_id})
        ON CREATE SET b.first_seen = $now, b.last_seen = $now, b.total_mentions = 0
        MERGE (a)-[r:COMPETES_WITH]->(b)
        ON CREATE SET
            r.competition_score  = $score,
            r.scan_id            = $scan_id,
            r.created_at         = $now,
            r.last_updated       = $now
        ON MATCH SET
            r.competition_score  = $score,
            r.scan_id            = $scan_id,
            r.last_updated       = $now
        """

        self._safe_write(query, {
            'name_a': name_a,
            'name_b': name_b,
            'category_id': category_id,
            'score': competition_score,
            'scan_id': scan_id,
            'now': now,
        })

    def add_brand_category_edge(
        self,
        brand_name: str,
        category_id: int,
        scan_id: str,
        mention_rate: float = 0.0,
        sov: float = 0.0,
        rank: int = 0,
    ) -> None:
        """Add or update a MENTIONED_IN edge from Brand to Category."""
        now = self._now_iso()

        query = """
        MERGE (b:Brand {name: $brand_name, category_id: $category_id})
        ON CREATE SET b.first_seen = $now, b.last_seen = $now, b.total_mentions = 0
        MERGE (c:Category {id: $category_id})
        MERGE (b)-[r:MENTIONED_IN]->(c)
        ON CREATE SET
            r.scan_id      = $scan_id,
            r.mention_rate = $mention_rate,
            r.sov          = $sov,
            r.rank         = $rank,
            r.created_at   = $now,
            r.last_updated = $now
        ON MATCH SET
            r.scan_id      = $scan_id,
            r.mention_rate = $mention_rate,
            r.sov          = $sov,
            r.rank         = $rank,
            r.last_updated = $now
        """

        self._safe_write(query, {
            'brand_name': brand_name,
            'category_id': category_id,
            'scan_id': scan_id,
            'mention_rate': mention_rate,
            'sov': sov,
            'rank': rank,
            'now': now,
        })

    def add_brand_belongs_to(self, brand_name: str, category_id: int) -> None:
        """Add a BELONGS_TO edge from Brand to Category."""
        now = self._now_iso()

        query = """
        MERGE (b:Brand {name: $brand_name, category_id: $category_id})
        ON CREATE SET b.first_seen = $now, b.last_seen = $now, b.total_mentions = 0
        MERGE (c:Category {id: $category_id})
        MERGE (b)-[r:BELONGS_TO]->(c)
        ON CREATE SET r.created_at = $now
        SET r.last_updated = $now
        """

        self._safe_write(query, {
            'brand_name': brand_name,
            'category_id': category_id,
            'now': now,
        })

    # ── Bulk Operations ──────────────────────────────────────────────────

    def bulk_upsert_from_mentions(
        self,
        mentions_data: list[dict],
        category_id: int,
        scan_id: str,
    ) -> dict:
        """
        Bulk upsert nodes and edges from extracted CategoryBrandMention data.

        Each entry in *mentions_data* should look like::

            {
                "brand_name": "CeraVe",
                "adjectives": ["gentle", "affordable"],
                "features": ["SPF 50", "fragrance-free"],
                "problems_addressed": ["acne", "dryness"],
                "trust_signals": ["dermatologist-recommended"],
                "ingredients": ["ceramides", "niacinamide"],
                "publishers": ["Healthline"],
            }

        Returns ``{"nodes_created": int, "edges_created": int}``.
        Uses ``UNWIND`` for batch performance.
        """
        if not mentions_data:
            return {'nodes_created': 0, 'edges_created': 0}

        now = self._now_iso()

        # Build flat lists for UNWIND batches
        brand_rows = []
        edge_rows = []

        entity_field_map = {
            'ingredients': ('Ingredient', 'ASSOCIATED_WITH'),
            'adjectives': ('Adjective', 'DESCRIBED_AS'),
            'features': ('Feature', 'HAS_FEATURE'),
            'problems_addressed': ('Problem', 'RECOMMENDED_FOR'),
            'trust_signals': ('TrustSignal', 'ENDORSED_BY'),
            'publishers': ('Publisher', 'CITED_BY'),
        }

        for mention in mentions_data:
            brand_name = mention.get('brand_name', '').strip()
            if not brand_name:
                continue
            brand_rows.append(brand_name)

            for field, (entity_type, rel_type) in entity_field_map.items():
                for entity_name in (mention.get(field) or []):
                    entity_name = entity_name.strip()
                    if not entity_name:
                        continue
                    edge_rows.append({
                        'brand_name': brand_name,
                        'entity_name': entity_name,
                        'entity_type': entity_type,
                        'rel_type': rel_type,
                    })

        # ── Step 1: Batch upsert Brand nodes ─────────────────────────────
        brand_query = """
        UNWIND $brands AS bname
        MERGE (b:Brand {name: bname, category_id: $category_id})
        ON CREATE SET
            b.first_seen     = $now,
            b.last_seen      = $now,
            b.total_mentions = 1
        ON MATCH SET
            b.last_seen      = $now,
            b.total_mentions = b.total_mentions + 1
        RETURN count(b) AS cnt
        """

        brand_count = self._safe_write(
            brand_query,
            {'brands': list(set(brand_rows)), 'category_id': category_id, 'now': now},
            transform=lambda res: (list(res))[0]['cnt'] if res else 0,
        ) or 0

        # ── Step 2: Batch upsert entity nodes and edges by type ──────────
        # Group edge_rows by (entity_type, rel_type) for separate UNWIND queries
        # because Cypher does not allow parameterised labels or relationship types.
        from collections import defaultdict as _dd
        grouped: dict[tuple[str, str], list[dict]] = _dd(list)
        for row in edge_rows:
            key = (row['entity_type'], row['rel_type'])
            grouped[key].append({
                'brand_name': row['brand_name'],
                'entity_name': row['entity_name'],
            })

        total_edges = 0
        total_entity_nodes = 0

        for (entity_type, rel_type), rows in grouped.items():
            # Entity type and rel_type are from our hard-coded allowlists — safe to inject.
            edge_query = f"""
            UNWIND $rows AS row
            MERGE (b:Brand {{name: row.brand_name, category_id: $category_id}})
            ON CREATE SET b.first_seen = $now, b.last_seen = $now, b.total_mentions = 0
            MERGE (e:{entity_type} {{name: row.entity_name, category_id: $category_id}})
            ON CREATE SET e.created_at = $now
            SET e.last_updated = $now
            MERGE (b)-[r:{rel_type}]->(e)
            ON CREATE SET
                r.weight            = 1.0,
                r.observation_count = 1,
                r.scan_id           = $scan_id,
                r.created_at        = $now,
                r.last_updated      = $now
            ON MATCH SET
                r.observation_count = r.observation_count + 1,
                r.scan_id           = $scan_id,
                r.last_updated      = $now
            RETURN count(DISTINCT e) AS entities, count(r) AS edges
            """

            counts = self._safe_write(
                edge_query,
                {'rows': rows, 'category_id': category_id, 'scan_id': scan_id, 'now': now},
                transform=lambda res: (
                    lambda recs: {'entities': recs[0]['entities'], 'edges': recs[0]['edges']}
                    if recs else {'entities': 0, 'edges': 0}
                )(list(res)),
            ) or {'entities': 0, 'edges': 0}

            total_entity_nodes += counts['entities']
            total_edges += counts['edges']

        result = {
            'nodes_created': brand_count + total_entity_nodes,
            'edges_created': total_edges,
        }
        logger.info(
            "Bulk upsert complete for category_id=%s scan_id=%s: %s",
            category_id, scan_id, result,
        )
        return result

    # ── Query: Centrality & Influence ────────────────────────────────────

    def compute_brand_centrality(
        self,
        category_id: int,
        scan_id: str = None,
    ) -> list[dict]:
        """
        Compute degree centrality for all brands in a category.

        Returns a list sorted by degree centrality descending::

            [{
                "brand_name": str,
                "degree_centrality": float,
                "total_edges": int,
                "entity_counts": {
                    "ingredients": int,
                    "adjectives": int,
                    "problems": int,
                    "features": int,
                    "trust_signals": int,
                    "publishers": int,
                }
            }, ...]
        """
        # We count all outgoing relationships from Brand nodes in this category.
        # Optionally filtered by scan_id on the edge.
        scan_filter = "AND r.scan_id = $scan_id" if scan_id else ""

        query = f"""
        MATCH (b:Brand {{category_id: $category_id}})
        OPTIONAL MATCH (b)-[r]->()
            WHERE type(r) IN $rel_types {scan_filter}
        WITH b,
             count(r) AS total_edges,
             sum(CASE WHEN type(r) = 'ASSOCIATED_WITH' THEN 1 ELSE 0 END) AS ingredients,
             sum(CASE WHEN type(r) = 'DESCRIBED_AS' THEN 1 ELSE 0 END) AS adjectives,
             sum(CASE WHEN type(r) = 'RECOMMENDED_FOR' THEN 1 ELSE 0 END) AS problems,
             sum(CASE WHEN type(r) = 'HAS_FEATURE' THEN 1 ELSE 0 END) AS features,
             sum(CASE WHEN type(r) = 'ENDORSED_BY' THEN 1 ELSE 0 END) AS trust_signals,
             sum(CASE WHEN type(r) = 'CITED_BY' THEN 1 ELSE 0 END) AS publishers
        RETURN
             b.name AS brand_name,
             total_edges,
             ingredients, adjectives, problems, features, trust_signals, publishers
        ORDER BY total_edges DESC
        """

        rel_types = list(VALID_RELATIONSHIPS)
        params = {'category_id': category_id, 'rel_types': rel_types}
        if scan_id:
            params['scan_id'] = scan_id

        rows = self._safe_read(query, params, transform=lambda res: [dict(r) for r in res])

        # Compute degree centrality: normalized by max edges across brands.
        max_edges = max((r['total_edges'] for r in rows), default=1) or 1

        results = []
        for row in rows:
            results.append({
                'brand_name': row['brand_name'],
                'degree_centrality': round(row['total_edges'] / max_edges, 4),
                'total_edges': row['total_edges'],
                'entity_counts': {
                    'ingredients': row['ingredients'],
                    'adjectives': row['adjectives'],
                    'problems': row['problems'],
                    'features': row['features'],
                    'trust_signals': row['trust_signals'],
                    'publishers': row['publishers'],
                },
            })
        return results

    def compute_betweenness_centrality(self, category_id: int) -> list[dict]:
        """
        Compute betweenness centrality for brands in a category.

        Attempts to use the Neo4j Graph Data Science (GDS) library first.
        Falls back to an approximation based on shortest-path counting
        if GDS is unavailable.

        Returns ``[{"brand_name": str, "betweenness_centrality": float}, ...]``
        sorted descending.
        """
        # ── Try GDS first ────────────────────────────────────────────────
        if self._gds_available():
            return self._betweenness_via_gds(category_id)

        # ── Fallback: approximate via shared-neighbour counting ──────────
        # For each brand, count how many unique (entity, other_brand) pairs
        # connect through it.  This is a rough proxy for betweenness.
        query = """
        MATCH (b:Brand {category_id: $category_id})-[r1]->(e)<-[r2]-(other:Brand {category_id: $category_id})
        WHERE b <> other
        WITH b, count(DISTINCT other) AS bridge_count
        RETURN b.name AS brand_name, bridge_count
        ORDER BY bridge_count DESC
        """

        rows = self._safe_read(query, {'category_id': category_id},
                               transform=lambda res: [dict(r) for r in res])

        max_bridge = max((r['bridge_count'] for r in rows), default=1) or 1
        return [
            {
                'brand_name': row['brand_name'],
                'betweenness_centrality': round(row['bridge_count'] / max_bridge, 4),
            }
            for row in rows
        ]

    def _gds_available(self) -> bool:
        """Check whether the GDS library is installed in the Neo4j instance."""
        check = self._safe_read(
            "CALL dbms.procedures() YIELD name WHERE name STARTS WITH 'gds.' RETURN count(*) AS cnt",
            transform=lambda res: (list(res))[0]['cnt'] if res else 0,
        )
        return bool(check)

    def _betweenness_via_gds(self, category_id: int) -> list[dict]:
        """Compute betweenness centrality using the GDS library (projected in-memory graph)."""
        graph_name = f"category_{category_id}_betweenness"

        # Drop the graph if it already exists (idempotent).
        self._safe_write(
            "CALL gds.graph.drop($name, false)",
            {'name': graph_name},
        )

        # Project a subgraph for this category.
        project_query = """
        CALL gds.graph.project.cypher(
            $name,
            'MATCH (n) WHERE n.category_id = $cid OR n:Category RETURN id(n) AS id',
            'MATCH (n)-[r]->(m) RETURN id(n) AS source, id(m) AS target, type(r) AS type',
            {parameters: {cid: $category_id}}
        )
        """
        self._safe_write(project_query, {'name': graph_name, 'category_id': category_id})

        # Run betweenness centrality.
        result_query = """
        CALL gds.betweenness.stream($name)
        YIELD nodeId, score
        WITH gds.util.asNode(nodeId) AS node, score
        WHERE node:Brand AND node.category_id = $category_id
        RETURN node.name AS brand_name, score AS betweenness_centrality
        ORDER BY betweenness_centrality DESC
        """
        rows = self._safe_read(
            result_query,
            {'name': graph_name, 'category_id': category_id},
            transform=lambda res: [dict(r) for r in res],
        )

        # Cleanup projected graph.
        self._safe_write("CALL gds.graph.drop($name, false)", {'name': graph_name})

        # Normalize to 0-1
        max_score = max((r['betweenness_centrality'] for r in rows), default=1) or 1
        return [
            {
                'brand_name': row['brand_name'],
                'betweenness_centrality': round(row['betweenness_centrality'] / max_score, 4),
            }
            for row in rows
        ]

    def get_brand_dominance_scores(
        self,
        category_id: int,
        scan_id: str,
    ) -> list[dict]:
        """
        Compute a composite dominance score per brand.

        The score is a weighted sum of:

        - **degree centrality** (40%) — breadth of entity associations
        - **mention_rate** from the ``MENTIONED_IN`` edge (30%)
        - **co-occurrence diversity** (15%) — how many other brands this brand co-occurs with
        - **trust_signal count** (15%) — number of trust endorsements

        Returns a list sorted by dominance_score descending::

            [{
                "brand_name": str,
                "dominance_score": float,
                "components": {
                    "degree_centrality": float,
                    "mention_rate": float,
                    "co_occurrence_diversity": float,
                    "trust_signal_count": int
                }
            }, ...]
        """
        query = """
        MATCH (b:Brand {category_id: $category_id})

        // Degree centrality (outgoing entity edges)
        OPTIONAL MATCH (b)-[r_ent]->()
            WHERE type(r_ent) IN $rel_types AND r_ent.scan_id = $scan_id
        WITH b, count(r_ent) AS total_edges

        // Mention rate from MENTIONED_IN edge
        OPTIONAL MATCH (b)-[r_mi:MENTIONED_IN]->(c:Category {id: $category_id})
            WHERE r_mi.scan_id = $scan_id
        WITH b, total_edges,
             coalesce(r_mi.mention_rate, 0.0) AS mention_rate

        // Co-occurrence diversity
        OPTIONAL MATCH (b)-[r_co:CO_OCCURS_WITH]-(other:Brand {category_id: $category_id})
            WHERE r_co.scan_id = $scan_id
        WITH b, total_edges, mention_rate,
             count(DISTINCT other) AS co_occurrence_diversity

        // Trust signals
        OPTIONAL MATCH (b)-[r_ts:ENDORSED_BY]->(ts:TrustSignal {category_id: $category_id})
            WHERE r_ts.scan_id = $scan_id
        WITH b, total_edges, mention_rate, co_occurrence_diversity,
             count(r_ts) AS trust_signal_count

        RETURN
            b.name AS brand_name,
            total_edges,
            mention_rate,
            co_occurrence_diversity,
            trust_signal_count
        """

        rel_types = list(VALID_RELATIONSHIPS)
        rows = self._safe_read(
            query,
            {'category_id': category_id, 'scan_id': scan_id, 'rel_types': rel_types},
            transform=lambda res: [dict(r) for r in res],
        )

        if not rows:
            return []

        # Normalize each component to 0-1 range
        max_edges = max(r['total_edges'] for r in rows) or 1
        max_mention = max(r['mention_rate'] for r in rows) or 1.0
        max_co = max(r['co_occurrence_diversity'] for r in rows) or 1
        max_ts = max(r['trust_signal_count'] for r in rows) or 1

        results = []
        for row in rows:
            norm_degree = row['total_edges'] / max_edges
            norm_mention = row['mention_rate'] / max_mention
            norm_co = row['co_occurrence_diversity'] / max_co
            norm_ts = row['trust_signal_count'] / max_ts

            dominance = (
                0.40 * norm_degree
                + 0.30 * norm_mention
                + 0.15 * norm_co
                + 0.15 * norm_ts
            )

            results.append({
                'brand_name': row['brand_name'],
                'dominance_score': round(dominance, 4),
                'components': {
                    'degree_centrality': round(norm_degree, 4),
                    'mention_rate': round(row['mention_rate'], 4),
                    'co_occurrence_diversity': row['co_occurrence_diversity'],
                    'trust_signal_count': row['trust_signal_count'],
                },
            })

        results.sort(key=lambda x: x['dominance_score'], reverse=True)
        return results

    # ── Query: Competitive Adjacency ─────────────────────────────────────

    def get_competitive_adjacency(
        self,
        category_id: int,
        scan_id: str = None,
    ) -> list[dict]:
        """
        Get the co-occurrence map showing which brands are perceived as competitors.

        Returns::

            [{
                "brand_a": str,
                "brand_b": str,
                "co_occurrence_rate": float,
                "shared_entities": [str]
            }, ...]
        """
        scan_filter = "AND r_co.scan_id = $scan_id" if scan_id else ""

        query = f"""
        MATCH (a:Brand {{category_id: $category_id}})-[r_co:CO_OCCURS_WITH]-(b:Brand {{category_id: $category_id}})
        WHERE id(a) < id(b) {scan_filter}
        WITH a, b, r_co

        // Find shared entity neighbours
        OPTIONAL MATCH (a)-[]->(e)<-[]-(b)
        WHERE e.category_id = $category_id
        WITH a, b, r_co, collect(DISTINCT e.name) AS shared

        RETURN
            a.name AS brand_a,
            b.name AS brand_b,
            r_co.co_occurrence_rate AS co_occurrence_rate,
            shared AS shared_entities
        ORDER BY co_occurrence_rate DESC
        """

        params: dict = {'category_id': category_id}
        if scan_id:
            params['scan_id'] = scan_id

        return self._safe_read(query, params, transform=lambda res: [dict(r) for r in res])

    def get_brand_competitors(
        self,
        brand_name: str,
        category_id: int,
        top_k: int = 10,
    ) -> list[dict]:
        """
        Get top competitors for a specific brand based on co-occurrence and shared entities.

        Returns::

            [{
                "competitor": str,
                "co_occurrence_rate": float,
                "shared_ingredients": [str],
                "shared_problems": [str]
            }, ...]
        """
        query = """
        MATCH (b:Brand {name: $brand_name, category_id: $category_id})
              -[r_co:CO_OCCURS_WITH]-
              (comp:Brand {category_id: $category_id})

        // Shared ingredients
        OPTIONAL MATCH (b)-[:ASSOCIATED_WITH]->(ing:Ingredient {category_id: $category_id})
                        <-[:ASSOCIATED_WITH]-(comp)
        WITH b, comp, r_co, collect(DISTINCT ing.name) AS shared_ingredients

        // Shared problems
        OPTIONAL MATCH (b)-[:RECOMMENDED_FOR]->(prob:Problem {category_id: $category_id})
                        <-[:RECOMMENDED_FOR]-(comp)
        WITH comp, r_co, shared_ingredients, collect(DISTINCT prob.name) AS shared_problems

        RETURN
            comp.name AS competitor,
            r_co.co_occurrence_rate AS co_occurrence_rate,
            shared_ingredients,
            shared_problems
        ORDER BY co_occurrence_rate DESC
        LIMIT $top_k
        """

        return self._safe_read(
            query,
            {'brand_name': brand_name, 'category_id': category_id, 'top_k': top_k},
            transform=lambda res: [dict(r) for r in res],
        )

    # ── Query: Entity Authority ──────────────────────────────────────────

    def get_ingredient_authority(
        self,
        category_id: int,
        scan_id: str = None,
    ) -> list[dict]:
        """
        Which brands dominate which ingredients.

        Returns::

            [{
                "ingredient": str,
                "dominant_brand": str,
                "brands": [{"name": str, "weight": float}],
                "total_associations": int
            }, ...]

        Sorted by total_associations descending.
        """
        scan_filter = "AND r.scan_id = $scan_id" if scan_id else ""

        query = f"""
        MATCH (b:Brand {{category_id: $category_id}})-[r:ASSOCIATED_WITH]->(i:Ingredient {{category_id: $category_id}})
        WHERE true {scan_filter}
        WITH i,
             collect({{name: b.name, weight: r.weight}}) AS brands,
             count(r) AS total_associations
        UNWIND brands AS brand_entry
        WITH i, brands, total_associations, brand_entry
        ORDER BY brand_entry.weight DESC
        WITH i,
             collect(brand_entry) AS sorted_brands,
             total_associations
        RETURN
            i.name AS ingredient,
            sorted_brands[0].name AS dominant_brand,
            sorted_brands AS brands,
            total_associations
        ORDER BY total_associations DESC
        """

        params: dict = {'category_id': category_id}
        if scan_id:
            params['scan_id'] = scan_id

        return self._safe_read(query, params, transform=lambda res: [dict(r) for r in res])

    def get_problem_authority(self, category_id: int) -> list[dict]:
        """
        Which brands dominate which problems / concerns.

        Returns::

            [{
                "problem": str,
                "dominant_brand": str,
                "brands": [{"name": str, "weight": float}]
            }, ...]
        """
        query = """
        MATCH (b:Brand {category_id: $category_id})-[r:RECOMMENDED_FOR]->(p:Problem {category_id: $category_id})
        WITH p,
             collect({name: b.name, weight: r.weight}) AS brands
        UNWIND brands AS brand_entry
        WITH p, brands, brand_entry
        ORDER BY brand_entry.weight DESC
        WITH p, collect(brand_entry) AS sorted_brands
        RETURN
            p.name AS problem,
            sorted_brands[0].name AS dominant_brand,
            sorted_brands AS brands
        ORDER BY size(sorted_brands) DESC
        """

        return self._safe_read(
            query,
            {'category_id': category_id},
            transform=lambda res: [dict(r) for r in res],
        )

    def get_brand_profile(self, brand_name: str, category_id: int) -> dict:
        """
        Full brand profile assembled from the knowledge graph.

        Returns::

            {
                "brand_name": str,
                "ingredients": [{"name": str, "weight": float}],
                "adjectives": [{"name": str, "weight": float}],
                "problems": [{"name": str, "weight": float}],
                "features": [{"name": str, "weight": float}],
                "trust_signals": [{"name": str, "weight": float}],
                "publishers": [{"name": str, "weight": float}],
                "competitors": [{"name": str, "co_occurrence_rate": float}],
                "centrality": float,
                "dominance_score": float | None
            }
        """
        # ── Entity associations ──────────────────────────────────────────
        entity_query = """
        MATCH (b:Brand {name: $brand_name, category_id: $category_id})

        OPTIONAL MATCH (b)-[r1:ASSOCIATED_WITH]->(ing:Ingredient {category_id: $category_id})
        WITH b, collect(DISTINCT {name: ing.name, weight: r1.weight}) AS ingredients

        OPTIONAL MATCH (b)-[r2:DESCRIBED_AS]->(adj:Adjective {category_id: $category_id})
        WITH b, ingredients, collect(DISTINCT {name: adj.name, weight: r2.weight}) AS adjectives

        OPTIONAL MATCH (b)-[r3:RECOMMENDED_FOR]->(prob:Problem {category_id: $category_id})
        WITH b, ingredients, adjectives,
             collect(DISTINCT {name: prob.name, weight: r3.weight}) AS problems

        OPTIONAL MATCH (b)-[r4:HAS_FEATURE]->(feat:Feature {category_id: $category_id})
        WITH b, ingredients, adjectives, problems,
             collect(DISTINCT {name: feat.name, weight: r4.weight}) AS features

        OPTIONAL MATCH (b)-[r5:ENDORSED_BY]->(ts:TrustSignal {category_id: $category_id})
        WITH b, ingredients, adjectives, problems, features,
             collect(DISTINCT {name: ts.name, weight: r5.weight}) AS trust_signals

        OPTIONAL MATCH (b)-[r6:CITED_BY]->(pub:Publisher {category_id: $category_id})
        WITH b, ingredients, adjectives, problems, features, trust_signals,
             collect(DISTINCT {name: pub.name, weight: r6.weight}) AS publishers

        OPTIONAL MATCH (b)-[r_co:CO_OCCURS_WITH]-(comp:Brand {category_id: $category_id})
        WITH b, ingredients, adjectives, problems, features, trust_signals, publishers,
             collect(DISTINCT {name: comp.name, co_occurrence_rate: r_co.co_occurrence_rate}) AS competitors

        RETURN
            b.name AS brand_name,
            ingredients, adjectives, problems, features, trust_signals, publishers,
            competitors
        """

        rows = self._safe_read(
            entity_query,
            {'brand_name': brand_name, 'category_id': category_id},
            transform=lambda res: [dict(r) for r in res],
        )

        if not rows:
            return {
                'brand_name': brand_name,
                'ingredients': [],
                'adjectives': [],
                'problems': [],
                'features': [],
                'trust_signals': [],
                'publishers': [],
                'competitors': [],
                'centrality': 0.0,
                'dominance_score': None,
            }

        row = rows[0]

        # Filter out null entries (from OPTIONAL MATCHes that didn't match)
        def _clean(lst):
            return [item for item in lst if item.get('name') is not None]

        # ── Centrality for this brand ────────────────────────────────────
        centrality_results = self.compute_brand_centrality(category_id)
        centrality = 0.0
        for cr in centrality_results:
            if cr['brand_name'] == brand_name:
                centrality = cr['degree_centrality']
                break

        return {
            'brand_name': row['brand_name'],
            'ingredients': _clean(row.get('ingredients', [])),
            'adjectives': _clean(row.get('adjectives', [])),
            'problems': _clean(row.get('problems', [])),
            'features': _clean(row.get('features', [])),
            'trust_signals': _clean(row.get('trust_signals', [])),
            'publishers': _clean(row.get('publishers', [])),
            'competitors': _clean(row.get('competitors', [])),
            'centrality': centrality,
            'dominance_score': None,  # Requires scan_id; call get_brand_dominance_scores separately
        }

    # ── Drift Detection ──────────────────────────────────────────────────

    def detect_edge_drift(
        self,
        category_id: int,
        scan_id_current: str,
        scan_id_previous: str,
    ) -> dict:
        """
        Compare two scans to detect graph changes.

        Returns::

            {
                "new_brands": [str],
                "lost_brands": [str],
                "new_edges": [{"type": str, "source": str, "target": str}],
                "lost_edges": [{"type": str, "source": str, "target": str}],
                "weight_changes": [{
                    "type": str, "source": str, "target": str,
                    "old_weight": float, "new_weight": float, "delta": float
                }]
            }
        """
        result = {
            'new_brands': [],
            'lost_brands': [],
            'new_edges': [],
            'lost_edges': [],
            'weight_changes': [],
        }

        # ── Brand drift ─────────────────────────────────────────────────
        brand_query = """
        // Brands seen in current scan
        OPTIONAL MATCH (b_curr:Brand {category_id: $category_id})-[r_curr]-()
            WHERE r_curr.scan_id = $current
        WITH collect(DISTINCT b_curr.name) AS current_brands

        // Brands seen in previous scan
        OPTIONAL MATCH (b_prev:Brand {category_id: $category_id})-[r_prev]-()
            WHERE r_prev.scan_id = $previous
        WITH current_brands, collect(DISTINCT b_prev.name) AS previous_brands

        RETURN current_brands, previous_brands
        """

        brand_rows = self._safe_read(
            brand_query,
            {
                'category_id': category_id,
                'current': scan_id_current,
                'previous': scan_id_previous,
            },
            transform=lambda res: [dict(r) for r in res],
        )

        if brand_rows:
            current_brands = set(brand_rows[0].get('current_brands', []))
            previous_brands = set(brand_rows[0].get('previous_brands', []))
            # Filter out None values that might come from unmatched OPTIONAL MATCH
            current_brands.discard(None)
            previous_brands.discard(None)
            result['new_brands'] = sorted(current_brands - previous_brands)
            result['lost_brands'] = sorted(previous_brands - current_brands)

        # ── Edge drift ───────────────────────────────────────────────────
        edge_query = """
        // Current edges
        OPTIONAL MATCH (src:Brand {category_id: $category_id})-[r_curr]->(tgt)
            WHERE r_curr.scan_id = $current
              AND tgt.category_id = $category_id
        WITH collect({type: type(r_curr), source: src.name, target: tgt.name, weight: r_curr.weight}) AS current_edges

        // Previous edges
        OPTIONAL MATCH (src:Brand {category_id: $category_id})-[r_prev]->(tgt)
            WHERE r_prev.scan_id = $previous
              AND tgt.category_id = $category_id
        WITH current_edges,
             collect({type: type(r_prev), source: src.name, target: tgt.name, weight: r_prev.weight}) AS previous_edges

        RETURN current_edges, previous_edges
        """

        edge_rows = self._safe_read(
            edge_query,
            {
                'category_id': category_id,
                'current': scan_id_current,
                'previous': scan_id_previous,
            },
            transform=lambda res: [dict(r) for r in res],
        )

        if edge_rows:
            current_edges_raw = edge_rows[0].get('current_edges', [])
            previous_edges_raw = edge_rows[0].get('previous_edges', [])

            # Filter out None entries
            current_edges_raw = [e for e in current_edges_raw if e.get('source') is not None]
            previous_edges_raw = [e for e in previous_edges_raw if e.get('source') is not None]

            # Build lookup dicts keyed by (type, source, target)
            def _edge_key(e):
                return (e['type'], e['source'], e['target'])

            current_map = {_edge_key(e): e for e in current_edges_raw}
            previous_map = {_edge_key(e): e for e in previous_edges_raw}

            current_keys = set(current_map.keys())
            previous_keys = set(previous_map.keys())

            result['new_edges'] = [
                {'type': k[0], 'source': k[1], 'target': k[2]}
                for k in sorted(current_keys - previous_keys)
            ]
            result['lost_edges'] = [
                {'type': k[0], 'source': k[1], 'target': k[2]}
                for k in sorted(previous_keys - current_keys)
            ]

            # Weight changes on edges present in both scans
            shared_keys = current_keys & previous_keys
            for key in sorted(shared_keys):
                old_w = previous_map[key].get('weight')
                new_w = current_map[key].get('weight')
                if old_w is not None and new_w is not None and old_w != new_w:
                    result['weight_changes'].append({
                        'type': key[0],
                        'source': key[1],
                        'target': key[2],
                        'old_weight': old_w,
                        'new_weight': new_w,
                        'delta': round(new_w - old_w, 4),
                    })

        return result

    # ── Cleanup ──────────────────────────────────────────────────────────

    def delete_scan_data(self, scan_id: str) -> None:
        """Remove all edges tagged with a specific scan_id."""
        query = """
        MATCH ()-[r]->()
        WHERE r.scan_id = $scan_id
        DELETE r
        """
        self._safe_write(query, {'scan_id': scan_id})
        logger.info("Deleted all edges for scan_id=%s", scan_id)

    def delete_category_data(self, category_id: int) -> None:
        """
        Remove all nodes and edges for a category.

        Detaches and deletes all nodes with the given category_id, plus the
        Category node itself.
        """
        query = """
        MATCH (n)
        WHERE n.category_id = $category_id OR (n:Category AND n.id = $category_id)
        DETACH DELETE n
        """
        self._safe_write(query, {'category_id': category_id})
        logger.info("Deleted all graph data for category_id=%s", category_id)

    def get_graph_stats(self, category_id: int = None) -> dict:
        """
        Get graph statistics: node counts and edge counts by type.

        Returns::

            {
                "nodes": {
                    "Brand": int,
                    "Ingredient": int,
                    ...
                },
                "edges": {
                    "ASSOCIATED_WITH": int,
                    "DESCRIBED_AS": int,
                    ...
                },
                "total_nodes": int,
                "total_edges": int
            }
        """
        cat_filter = "WHERE n.category_id = $category_id" if category_id else ""
        cat_filter_edge = (
            "WHERE src.category_id = $category_id" if category_id else ""
        )

        node_query = f"""
        MATCH (n)
        {cat_filter}
        RETURN labels(n)[0] AS label, count(n) AS cnt
        """

        edge_query = f"""
        MATCH (src)-[r]->(tgt)
        {cat_filter_edge}
        RETURN type(r) AS rel_type, count(r) AS cnt
        """

        params = {'category_id': category_id} if category_id else {}

        node_rows = self._safe_read(
            node_query, params, transform=lambda res: [dict(r) for r in res],
        )
        edge_rows = self._safe_read(
            edge_query, params, transform=lambda res: [dict(r) for r in res],
        )

        nodes = {row['label']: row['cnt'] for row in node_rows if row.get('label')}
        edges = {row['rel_type']: row['cnt'] for row in edge_rows if row.get('rel_type')}

        return {
            'nodes': nodes,
            'edges': edges,
            'total_nodes': sum(nodes.values()),
            'total_edges': sum(edges.values()),
        }
