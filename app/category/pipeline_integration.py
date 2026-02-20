"""
Pipeline Integration Service for the Category Intelligence Engine.

Wires Pinecone (vector DB) and Neo4j (knowledge graph) into the category
scan pipeline as two new phases that run after metrics computation:

    Phase 5 — Embedding: embed responses + compute brand centroids in Pinecone
    Phase 6 — Knowledge Graph: push entity relationships to Neo4j

Both phases degrade gracefully when the backing service is not configured
or not reachable.  Results are stored in ``scan.metadata`` so they are
available via the existing API without additional endpoints.

This service is the ONLY place that calls PineconeService and Neo4jService
from the scan pipeline.  All external service calls are wrapped in
try/except with informative logging.
"""

import logging
from collections import defaultdict
from typing import Any, Dict, List, Optional

from django.db.models import Sum

from app.category.models import (
    CategoryBrandIndex,
    CategoryBrandMention,
    CategoryScan,
    CategoryScanExecution,
)

logger = logging.getLogger(__name__)


class PipelineIntegrationService:
    """
    Orchestrates Pinecone embedding and Neo4j knowledge-graph phases
    within the category scan pipeline.

    All PineconeService and Neo4jService imports are lazy (inside methods)
    to avoid import errors when the underlying libraries are not installed.
    """

    # Batch size for embedding operations.
    EMBEDDING_BATCH_SIZE = 50

    # ──────────────────────────────────────────────────────────────────────
    # Phase 5: Embedding
    # ──────────────────────────────────────────────────────────────────────

    def run_embedding_phase(self, scan: CategoryScan) -> dict:
        """
        Embed all completed responses and compute brand centroids in Pinecone.

        Steps:
            1. Store response embeddings in batches via
               ``PineconeService.store_response_embeddings_batch()``.
            2. Mark each execution's ``embedding_stored`` flag.
            3. Compute brand centroids by averaging response vectors for
               each brand discovered in the scan.

        Returns:
            Stats dict with keys ``responses_embedded``, ``brands_centroided``,
            ``errors``, and optionally ``skipped``.
        """
        try:
            from app.category.pinecone_service import PineconeService
        except ImportError:
            logger.info(
                "Scan %s: Pinecone library not installed — skipping embedding phase.",
                scan.pk,
            )
            return {'skipped': True, 'reason': 'pinecone library not installed'}

        pinecone_svc = PineconeService()

        # Check configuration before doing any work.
        if not pinecone_svc._is_configured():
            logger.info(
                "Scan %s: Pinecone is not configured — skipping embedding phase.",
                scan.pk,
            )
            return {'skipped': True, 'reason': 'pinecone not configured'}

        category = scan.category
        scan_id = str(scan.pk)
        category_id = category.pk

        stats: Dict[str, Any] = {
            'responses_embedded': 0,
            'brands_centroided': 0,
            'errors': [],
        }

        # ── Step 1: Embed responses ──────────────────────────────────────
        executions = list(
            CategoryScanExecution.objects.filter(
                scan=scan,
                status='completed',
                embedding_stored=False,
            ).select_related('prompt')
        )

        if not executions:
            logger.info(
                "Scan %s: no un-embedded completed executions — nothing to embed.",
                scan.pk,
            )
        else:
            logger.info(
                "Scan %s: embedding %d responses in batches of %d.",
                scan.pk, len(executions), self.EMBEDDING_BATCH_SIZE,
            )

            # Process in batches to keep memory and API payloads manageable.
            for batch_start in range(0, len(executions), self.EMBEDDING_BATCH_SIZE):
                batch = executions[batch_start:batch_start + self.EMBEDDING_BATCH_SIZE]

                items = []
                for execution in batch:
                    items.append({
                        'execution_id': str(execution.pk),
                        'text': execution.response_text,
                        'metadata': {
                            'category_id': category_id,
                            'scan_id': scan_id,
                            'type': 'response',
                            'prompt_stage': execution.prompt.stage,
                            'prompt_dimension': execution.prompt.dimension,
                            'prompt_intent': execution.prompt.intent_type,
                            'prompt_role': execution.prompt.prompt_role,
                        },
                    })

                try:
                    vector_ids = pinecone_svc.store_response_embeddings_batch(items)

                    # Mark successfully embedded executions.
                    to_update = []
                    for execution, vid in zip(batch, vector_ids):
                        if vid:
                            execution.embedding_stored = True
                            to_update.append(execution)
                            stats['responses_embedded'] += 1

                    if to_update:
                        CategoryScanExecution.objects.bulk_update(
                            to_update,
                            fields=['embedding_stored', 'updated_at'],
                            batch_size=100,
                        )

                    logger.info(
                        "Scan %s: embedded batch %d-%d (%d/%d succeeded).",
                        scan.pk,
                        batch_start,
                        batch_start + len(batch),
                        sum(1 for v in vector_ids if v),
                        len(batch),
                    )

                except Exception as exc:
                    error_msg = (
                        f"Embedding batch {batch_start}-"
                        f"{batch_start + len(batch)} failed: {exc}"
                    )
                    logger.exception("Scan %s: %s", scan.pk, error_msg)
                    stats['errors'].append(error_msg)

        # ── Step 2: Compute brand centroids ──────────────────────────────
        try:
            brand_mentions = (
                CategoryBrandMention.objects.filter(scan=scan)
                .values_list('brand_name', 'execution_id')
            )

            # Group execution IDs by brand name.
            brand_execution_map: Dict[str, List[str]] = defaultdict(list)
            for brand_name, execution_id in brand_mentions:
                brand_execution_map[brand_name].append(str(execution_id))

            # De-duplicate execution IDs per brand.
            for brand_name in brand_execution_map:
                brand_execution_map[brand_name] = list(
                    set(brand_execution_map[brand_name])
                )

            logger.info(
                "Scan %s: computing centroids for %d brands.",
                scan.pk, len(brand_execution_map),
            )

            for brand_name, exec_ids in brand_execution_map.items():
                try:
                    # Gather supplementary metadata from CategoryBrandIndex if available.
                    centroid_metadata: Dict[str, Any] = {
                        'category_id': category_id,
                    }
                    try:
                        brand_index = CategoryBrandIndex.objects.get(
                            scan=scan, brand_name=brand_name,
                        )
                        centroid_metadata['mention_rate'] = float(brand_index.mention_rate)
                        centroid_metadata['first_mention_share'] = float(brand_index.first_mention_share)
                        centroid_metadata['sov'] = float(brand_index.share_of_voice)
                    except CategoryBrandIndex.DoesNotExist:
                        pass

                    centroid_id = pinecone_svc.compute_brand_centroid(
                        scan_id=scan_id,
                        brand_name=brand_name,
                        execution_ids=exec_ids,
                        metadata=centroid_metadata,
                    )

                    if centroid_id:
                        stats['brands_centroided'] += 1

                        # Store centroid ID on the brand index record.
                        CategoryBrandIndex.objects.filter(
                            scan=scan, brand_name=brand_name,
                        ).update(embedding_id=centroid_id)

                except Exception as exc:
                    error_msg = (
                        f"Brand centroid for '{brand_name}' failed: {exc}"
                    )
                    logger.exception("Scan %s: %s", scan.pk, error_msg)
                    stats['errors'].append(error_msg)

        except Exception as exc:
            error_msg = f"Brand centroid phase failed: {exc}"
            logger.exception("Scan %s: %s", scan.pk, error_msg)
            stats['errors'].append(error_msg)

        logger.info(
            "Scan %s: embedding phase complete — %d responses embedded, "
            "%d brand centroids computed, %d errors.",
            scan.pk,
            stats['responses_embedded'],
            stats['brands_centroided'],
            len(stats['errors']),
        )

        return stats

    # ──────────────────────────────────────────────────────────────────────
    # Phase 6: Knowledge Graph
    # ──────────────────────────────────────────────────────────────────────

    def run_knowledge_graph_phase(self, scan: CategoryScan) -> dict:
        """
        Push entity relationships from the scan into the Neo4j knowledge graph.

        Steps:
            1. Ensure indexes and constraints exist.
            2. Upsert the Category node.
            3. Upsert Brand nodes with ``BELONGS_TO`` edges.
            4. Bulk-upsert entity edges from mention attributes
               (adjectives, features, problems_addressed, trust_signals).
            5. Compute co-occurrence edges between brands that appear in
               the same execution.
            6. Add ``MENTIONED_IN`` edges from brand to category with
               ``mention_rate``, ``sov``, ``rank`` from ``CategoryBrandIndex``.

        Returns:
            Stats dict with keys ``brands_upserted``, ``entities_created``,
            ``edges_created``, ``errors``, and optionally ``skipped``.
        """
        try:
            from app.category.neo4j_service import Neo4jService
        except ImportError:
            logger.info(
                "Scan %s: Neo4j library not installed — skipping KG phase.",
                scan.pk,
            )
            return {'skipped': True, 'reason': 'neo4j library not installed'}

        neo4j_svc = Neo4jService()

        # Test connectivity — if it fails, _available returns False.
        if not neo4j_svc._available:
            logger.info(
                "Scan %s: Neo4j is not available — skipping KG phase.",
                scan.pk,
            )
            return {'skipped': True, 'reason': 'neo4j not available'}

        category = scan.category
        category_id = category.pk
        scan_id = str(scan.pk)

        stats: Dict[str, Any] = {
            'brands_upserted': 0,
            'entities_created': 0,
            'edges_created': 0,
            'errors': [],
        }

        try:
            # ── Step 1: Ensure indexes ────────────────────────────────────
            try:
                neo4j_svc.ensure_indexes()
            except Exception as exc:
                logger.warning(
                    "Scan %s: ensure_indexes failed (continuing): %s",
                    scan.pk, exc,
                )

            # ── Step 2: Upsert category node ─────────────────────────────
            try:
                neo4j_svc.upsert_category(
                    category_id=category_id,
                    name=category.name,
                    industry=category.industry,
                )
            except Exception as exc:
                error_msg = f"Category node upsert failed: {exc}"
                logger.exception("Scan %s: %s", scan.pk, error_msg)
                stats['errors'].append(error_msg)

            # ── Step 3: Load all mentions and group by brand ─────────────
            mentions = list(
                CategoryBrandMention.objects.filter(scan=scan)
                .select_related('execution')
            )

            brand_mentions_map: Dict[str, List[CategoryBrandMention]] = defaultdict(list)
            for mention in mentions:
                brand_mentions_map[mention.brand_name].append(mention)

            logger.info(
                "Scan %s: processing %d brands for knowledge graph.",
                scan.pk, len(brand_mentions_map),
            )

            # ── Step 4: Upsert brands + BELONGS_TO + bulk entity edges ───
            for brand_name, brand_mention_list in brand_mentions_map.items():
                try:
                    # Total mentions for this brand in the scan.
                    total_mentions = len(brand_mention_list)

                    # Upsert brand node.
                    neo4j_svc.upsert_brand(
                        name=brand_name,
                        category_id=category_id,
                        properties={'total_mentions': total_mentions},
                    )
                    stats['brands_upserted'] += 1

                    # Add BELONGS_TO edge.
                    neo4j_svc.add_brand_belongs_to(
                        brand_name=brand_name,
                        category_id=category_id,
                    )

                except Exception as exc:
                    error_msg = (
                        f"Brand '{brand_name}' node/edge upsert failed: {exc}"
                    )
                    logger.exception("Scan %s: %s", scan.pk, error_msg)
                    stats['errors'].append(error_msg)

            # Bulk-upsert entity nodes and edges from mention attributes.
            try:
                bulk_mentions_data = []
                for brand_name, brand_mention_list in brand_mentions_map.items():
                    # Aggregate attributes across all mentions for this brand.
                    aggregated: Dict[str, List[str]] = {
                        'adjectives': [],
                        'features': [],
                        'problems_addressed': [],
                        'trust_signals': [],
                    }
                    for mention in brand_mention_list:
                        for field in aggregated:
                            values = getattr(mention, field, None) or []
                            aggregated[field].extend(values)

                    bulk_mentions_data.append({
                        'brand_name': brand_name,
                        'adjectives': aggregated['adjectives'],
                        'features': aggregated['features'],
                        'problems_addressed': aggregated['problems_addressed'],
                        'trust_signals': aggregated['trust_signals'],
                    })

                if bulk_mentions_data:
                    bulk_result = neo4j_svc.bulk_upsert_from_mentions(
                        mentions_data=bulk_mentions_data,
                        category_id=category_id,
                        scan_id=scan_id,
                    )
                    stats['entities_created'] += bulk_result.get('nodes_created', 0)
                    stats['edges_created'] += bulk_result.get('edges_created', 0)

            except Exception as exc:
                error_msg = f"Bulk entity upsert failed: {exc}"
                logger.exception("Scan %s: %s", scan.pk, error_msg)
                stats['errors'].append(error_msg)

            # ── Step 5: Co-occurrence edges ──────────────────────────────
            try:
                self._compute_and_store_co_occurrences(
                    neo4j_svc, scan, brand_mentions_map, category_id, scan_id, stats,
                )
            except Exception as exc:
                error_msg = f"Co-occurrence computation failed: {exc}"
                logger.exception("Scan %s: %s", scan.pk, error_msg)
                stats['errors'].append(error_msg)

            # ── Step 6: MENTIONED_IN edges from CategoryBrandIndex ───────
            try:
                brand_indices = CategoryBrandIndex.objects.filter(scan=scan)

                for bi in brand_indices:
                    try:
                        neo4j_svc.add_brand_category_edge(
                            brand_name=bi.brand_name,
                            category_id=category_id,
                            scan_id=scan_id,
                            mention_rate=float(bi.mention_rate),
                            sov=float(bi.share_of_voice),
                            rank=bi.rank,
                        )
                        stats['edges_created'] += 1
                    except Exception as exc:
                        error_msg = (
                            f"MENTIONED_IN edge for '{bi.brand_name}' failed: {exc}"
                        )
                        logger.warning("Scan %s: %s", scan.pk, error_msg)
                        stats['errors'].append(error_msg)

            except Exception as exc:
                error_msg = f"MENTIONED_IN phase failed: {exc}"
                logger.exception("Scan %s: %s", scan.pk, error_msg)
                stats['errors'].append(error_msg)

        finally:
            # Always close the driver to free connections.
            try:
                neo4j_svc.close()
            except Exception:
                pass

        logger.info(
            "Scan %s: knowledge graph phase complete — %d brands, "
            "%d entities, %d edges, %d errors.",
            scan.pk,
            stats['brands_upserted'],
            stats['entities_created'],
            stats['edges_created'],
            len(stats['errors']),
        )

        return stats

    # ──────────────────────────────────────────────────────────────────────
    # Narrative Clustering
    # ──────────────────────────────────────────────────────────────────────

    def run_narrative_clustering(
        self,
        scan: CategoryScan,
        n_clusters: Optional[int] = None,
    ) -> dict:
        """
        Cluster response embeddings to discover narrative territories.

        If *n_clusters* is ``None``, auto-detects a sensible value
        based on the number of brands discovered in the scan.

        Optionally labels each cluster using an LLM call (skipped if
        OpenAI is not configured or the call fails).

        Returns:
            Dict with ``clusters_found``, ``cluster_labels``, and
            ``brand_territory_map``.
        """
        try:
            from app.category.pinecone_service import PineconeService
        except ImportError:
            logger.info(
                "Scan %s: Pinecone library not installed — "
                "skipping narrative clustering.",
                scan.pk,
            )
            return {'skipped': True, 'reason': 'pinecone library not installed'}

        pinecone_svc = PineconeService()

        if not pinecone_svc._is_configured():
            logger.info(
                "Scan %s: Pinecone not configured — "
                "skipping narrative clustering.",
                scan.pk,
            )
            return {'skipped': True, 'reason': 'pinecone not configured'}

        category = scan.category
        category_id = category.pk
        scan_id = str(scan.pk)

        # Auto-detect n_clusters if not provided.
        if n_clusters is None:
            brands_discovered = scan.brands_discovered or 1
            n_clusters = min(10, brands_discovered // 3 + 2)

        logger.info(
            "Scan %s: running narrative clustering with k=%d.",
            scan.pk, n_clusters,
        )

        stats: Dict[str, Any] = {
            'clusters_found': 0,
            'cluster_labels': [],
            'brand_territory_map': {},
        }

        try:
            clusters = pinecone_svc.get_narrative_clusters(
                category_id=category_id,
                scan_id=scan_id,
                n_clusters=n_clusters,
            )

            if not clusters:
                logger.info(
                    "Scan %s: no clusters returned (insufficient data?).",
                    scan.pk,
                )
                return stats

            stats['clusters_found'] = len(clusters)

            # ── Optional LLM labeling ────────────────────────────────────
            cluster_labels = self._label_clusters(
                clusters, scan, pinecone_svc,
            )
            stats['cluster_labels'] = cluster_labels

            # ── Build brand-to-cluster map ───────────────────────────────
            # For each cluster, find which brands have response vectors in it.
            brand_territory_map = self._build_brand_territory_map(
                clusters, scan,
            )
            stats['brand_territory_map'] = brand_territory_map

            # ── Store results in scan metadata ───────────────────────────
            metadata = scan.metadata or {}
            metadata['narrative_clusters'] = {
                'n_clusters': len(clusters),
                'clusters': [
                    {
                        'cluster_id': c['cluster_id'],
                        'size': c['size'],
                        'label': (
                            cluster_labels[i]
                            if i < len(cluster_labels)
                            else f"Cluster {c['cluster_id']}"
                        ),
                        'response_ids': c['response_ids'][:20],  # cap for storage
                    }
                    for i, c in enumerate(clusters)
                ],
                'brand_territory_map': brand_territory_map,
            }
            scan.metadata = metadata
            scan.save(update_fields=['metadata', 'updated_at'])

        except Exception as exc:
            logger.exception(
                "Scan %s: narrative clustering failed: %s", scan.pk, exc,
            )
            stats['error'] = str(exc)

        logger.info(
            "Scan %s: narrative clustering complete — %d clusters found.",
            scan.pk, stats['clusters_found'],
        )

        return stats

    # ──────────────────────────────────────────────────────────────────────
    # Full Integration (convenience)
    # ──────────────────────────────────────────────────────────────────────

    def run_full_integration(self, scan: CategoryScan) -> dict:
        """
        Run embedding -> knowledge graph -> clustering in sequence.

        Each phase is wrapped in try/except so a failure in one does not
        block the others.  Updates ``scan.metadata`` with results from
        each phase.

        Returns:
            Combined stats from all phases.
        """
        combined: Dict[str, Any] = {
            'embedding': {},
            'knowledge_graph': {},
            'clustering': {},
        }

        # ── Phase 5: Embeddings ──────────────────────────────────────────
        try:
            logger.info("Scan %s: starting embedding phase.", scan.pk)
            combined['embedding'] = self.run_embedding_phase(scan)
        except Exception as exc:
            logger.exception(
                "Scan %s: embedding phase raised: %s", scan.pk, exc,
            )
            combined['embedding'] = {'error': str(exc)}

        # ── Phase 6: Knowledge Graph ─────────────────────────────────────
        try:
            logger.info("Scan %s: starting knowledge graph phase.", scan.pk)
            combined['knowledge_graph'] = self.run_knowledge_graph_phase(scan)
        except Exception as exc:
            logger.exception(
                "Scan %s: knowledge graph phase raised: %s", scan.pk, exc,
            )
            combined['knowledge_graph'] = {'error': str(exc)}

        # ── Narrative Clustering ─────────────────────────────────────────
        try:
            logger.info("Scan %s: starting narrative clustering.", scan.pk)
            combined['clustering'] = self.run_narrative_clustering(scan)
        except Exception as exc:
            logger.exception(
                "Scan %s: narrative clustering raised: %s", scan.pk, exc,
            )
            combined['clustering'] = {'error': str(exc)}

        # ── Persist combined results in scan metadata ────────────────────
        try:
            metadata = scan.metadata or {}
            metadata['integration_results'] = {
                'embedding': _safe_stats(combined['embedding']),
                'knowledge_graph': _safe_stats(combined['knowledge_graph']),
                'clustering_summary': {
                    'clusters_found': combined['clustering'].get('clusters_found', 0),
                },
            }
            scan.metadata = metadata
            scan.save(update_fields=['metadata', 'updated_at'])
        except Exception as exc:
            logger.warning(
                "Scan %s: failed to persist integration metadata: %s",
                scan.pk, exc,
            )

        logger.info(
            "Scan %s: full integration complete.  "
            "Embedding: %s | KG: %s | Clustering: %d clusters.",
            scan.pk,
            'skipped' if combined['embedding'].get('skipped') else
            f"{combined['embedding'].get('responses_embedded', '?')} embedded",
            'skipped' if combined['knowledge_graph'].get('skipped') else
            f"{combined['knowledge_graph'].get('brands_upserted', '?')} brands",
            combined['clustering'].get('clusters_found', 0),
        )

        return combined

    # ──────────────────────────────────────────────────────────────────────
    # Brand Dominance
    # ──────────────────────────────────────────────────────────────────────

    def compute_brand_dominance(self, scan: CategoryScan) -> dict:
        """
        Compute composite brand dominance scores from the knowledge graph,
        merged with ``CategoryBrandIndex`` data.

        Stores results in ``scan.metadata['dominance_scores']``.

        Returns:
            Dict keyed by brand name with dominance scores, or
            ``{'skipped': True}`` if Neo4j is unavailable.
        """
        try:
            from app.category.neo4j_service import Neo4jService
        except ImportError:
            return {'skipped': True, 'reason': 'neo4j library not installed'}

        neo4j_svc = Neo4jService()

        if not neo4j_svc._available:
            return {'skipped': True, 'reason': 'neo4j not available'}

        category_id = scan.category.pk
        scan_id = str(scan.pk)

        try:
            dominance_rows = neo4j_svc.get_brand_dominance_scores(
                category_id=category_id,
                scan_id=scan_id,
            )

            # Merge with CategoryBrandIndex data.
            brand_index_map = {
                bi.brand_name: bi
                for bi in CategoryBrandIndex.objects.filter(scan=scan)
            }

            dominance_scores: Dict[str, Any] = {}
            for row in dominance_rows:
                brand_name = row['brand_name']
                bi = brand_index_map.get(brand_name)
                entry = {
                    'dominance_score': row['dominance_score'],
                    'components': row['components'],
                }
                if bi:
                    entry['mention_rate'] = float(bi.mention_rate)
                    entry['share_of_voice'] = float(bi.share_of_voice)
                    entry['rank'] = bi.rank
                dominance_scores[brand_name] = entry

            # Persist in scan metadata.
            metadata = scan.metadata or {}
            metadata['dominance_scores'] = dominance_scores
            scan.metadata = metadata
            scan.save(update_fields=['metadata', 'updated_at'])

            return dominance_scores

        except Exception as exc:
            logger.exception(
                "Scan %s: brand dominance computation failed: %s",
                scan.pk, exc,
            )
            return {'error': str(exc)}
        finally:
            try:
                neo4j_svc.close()
            except Exception:
                pass

    # ──────────────────────────────────────────────────────────────────────
    # Competitive Adjacency
    # ──────────────────────────────────────────────────────────────────────

    def get_competitive_adjacency(self, scan: CategoryScan) -> dict:
        """
        Retrieve the competitive adjacency map from the knowledge graph.

        Formats the result as::

            {
                brand_a: [
                    {brand_b, shared_entities, co_occurrence_rate},
                    ...
                ]
            }

        Returns:
            Adjacency dict, or ``{'skipped': True}`` if Neo4j is unavailable.
        """
        try:
            from app.category.neo4j_service import Neo4jService
        except ImportError:
            return {'skipped': True, 'reason': 'neo4j library not installed'}

        neo4j_svc = Neo4jService()

        if not neo4j_svc._available:
            return {'skipped': True, 'reason': 'neo4j not available'}

        category_id = scan.category.pk

        try:
            raw_adjacency = neo4j_svc.get_competitive_adjacency(
                category_id=category_id,
            )

            # Reshape into {brand_a: [{brand_b, shared_entities, co_occurrence_rate}]}
            adjacency: Dict[str, list] = defaultdict(list)
            for row in raw_adjacency:
                brand_a = row.get('brand_a', '')
                brand_b = row.get('brand_b', '')
                shared = row.get('shared_entities', [])
                rate = row.get('co_occurrence_rate', 0.0)

                adjacency[brand_a].append({
                    'brand': brand_b,
                    'shared_entities': shared,
                    'co_occurrence_rate': rate,
                })
                adjacency[brand_b].append({
                    'brand': brand_a,
                    'shared_entities': shared,
                    'co_occurrence_rate': rate,
                })

            return dict(adjacency)

        except Exception as exc:
            logger.exception(
                "Scan %s: competitive adjacency retrieval failed: %s",
                scan.pk, exc,
            )
            return {'error': str(exc)}
        finally:
            try:
                neo4j_svc.close()
            except Exception:
                pass

    # ══════════════════════════════════════════════════════════════════════
    # Internal helpers
    # ══════════════════════════════════════════════════════════════════════

    def _compute_and_store_co_occurrences(
        self,
        neo4j_svc,
        scan: CategoryScan,
        brand_mentions_map: Dict[str, list],
        category_id: int,
        scan_id: str,
        stats: dict,
    ) -> None:
        """
        Compute co-occurrence edges: brands appearing in the same execution.

        For each pair of brands that appear in the same execution response,
        compute a co-occurrence rate = shared_executions / total_executions
        and store a ``CO_OCCURS_WITH`` edge in Neo4j.
        """
        # Build execution_id -> set of brand names.
        execution_brands: Dict[str, set] = defaultdict(set)
        for brand_name, mention_list in brand_mentions_map.items():
            for mention in mention_list:
                execution_brands[str(mention.execution_id)].add(brand_name)

        total_executions = (
            CategoryScanExecution.objects.filter(
                scan=scan, status='completed',
            ).count()
        ) or 1  # Avoid division by zero.

        # Count co-occurrences for each brand pair.
        pair_counts: Dict[tuple, int] = defaultdict(int)
        for exec_id, brands in execution_brands.items():
            brand_list = sorted(brands)
            for i in range(len(brand_list)):
                for j in range(i + 1, len(brand_list)):
                    pair_counts[(brand_list[i], brand_list[j])] += 1

        logger.info(
            "Scan %s: found %d brand co-occurrence pairs.",
            scan.pk, len(pair_counts),
        )

        for (brand_a, brand_b), count in pair_counts.items():
            try:
                co_occurrence_rate = count / total_executions
                neo4j_svc.add_brand_co_occurrence(
                    brand_a=brand_a,
                    brand_b=brand_b,
                    category_id=category_id,
                    scan_id=scan_id,
                    co_occurrence_rate=co_occurrence_rate,
                )
                stats['edges_created'] += 1
            except Exception as exc:
                error_msg = (
                    f"Co-occurrence edge '{brand_a}' <-> '{brand_b}' failed: {exc}"
                )
                logger.warning("Scan %s: %s", scan.pk, error_msg)
                stats['errors'].append(error_msg)

    def _label_clusters(
        self,
        clusters: List[dict],
        scan: CategoryScan,
        pinecone_svc,
    ) -> List[str]:
        """
        Generate short labels for each cluster using an LLM call.

        Samples 3-5 response IDs from each cluster, fetches their texts,
        and asks an LLM for a 2-4 word label.  Returns fallback labels
        (``"Cluster N"``) if the LLM is not configured or the call fails.
        """
        labels: List[str] = []

        # Check if OpenAI is available for labeling.
        try:
            from django.conf import settings as django_settings
            api_key = getattr(django_settings, 'OPENAI_API_KEY', '') or ''
            if not api_key or api_key == 'dummy-key-replace-me':
                logger.info(
                    "Scan %s: OpenAI not configured — using default cluster labels.",
                    scan.pk,
                )
                return [
                    f"Cluster {c['cluster_id']}" for c in clusters
                ]
        except Exception:
            return [f"Cluster {c['cluster_id']}" for c in clusters]

        try:
            from openai import OpenAI

            kwargs = {'api_key': api_key}
            base_url = getattr(django_settings, 'OPENAI_BASE_URL', '')
            if base_url:
                kwargs['base_url'] = base_url
            client = OpenAI(**kwargs)
        except Exception:
            return [f"Cluster {c['cluster_id']}" for c in clusters]

        for cluster in clusters:
            try:
                # Sample up to 5 response IDs from the cluster.
                sample_ids = cluster.get('response_ids', [])[:5]
                if not sample_ids:
                    labels.append(f"Cluster {cluster['cluster_id']}")
                    continue

                # Fetch response texts from execution records.
                # Response IDs from Pinecone have format "resp_{execution_id}".
                execution_ids = []
                for rid in sample_ids:
                    if rid.startswith('resp_'):
                        execution_ids.append(rid[5:])
                    else:
                        execution_ids.append(rid)

                sample_texts = list(
                    CategoryScanExecution.objects.filter(
                        pk__in=execution_ids,
                        status='completed',
                    ).values_list('response_text', flat=True)[:5]
                )

                if not sample_texts:
                    labels.append(f"Cluster {cluster['cluster_id']}")
                    continue

                # Truncate each response for the labeling prompt.
                truncated = [t[:500] for t in sample_texts]
                combined = '\n---\n'.join(truncated)

                response = client.chat.completions.create(
                    model='gpt-4o-mini',
                    messages=[
                        {
                            'role': 'system',
                            'content': (
                                'You are a category analyst. Given a set of AI '
                                'responses about products in a category, identify '
                                'the common theme or topic. Reply with ONLY a '
                                '2-4 word label. No explanation.'
                            ),
                        },
                        {
                            'role': 'user',
                            'content': (
                                'What topic/theme do these AI responses have in '
                                f'common?\n\n{combined}'
                            ),
                        },
                    ],
                    max_completion_tokens=20,
                    temperature=0.3,
                )

                label = (
                    response.choices[0].message.content or ''
                ).strip().strip('"').strip("'")

                labels.append(label if label else f"Cluster {cluster['cluster_id']}")

            except Exception as exc:
                logger.warning(
                    "Scan %s: cluster labeling failed for cluster %s: %s",
                    scan.pk, cluster.get('cluster_id'), exc,
                )
                labels.append(f"Cluster {cluster['cluster_id']}")

        return labels

    def _build_brand_territory_map(
        self,
        clusters: List[dict],
        scan: CategoryScan,
    ) -> Dict[str, Any]:
        """
        Build a mapping from brand names to their dominant narrative cluster.

        For each cluster, look up which executions are in it, then count
        brand mentions in those executions.  The result maps brand names
        to the cluster they are most associated with.
        """
        brand_cluster_counts: Dict[str, Dict[int, int]] = defaultdict(
            lambda: defaultdict(int)
        )

        for cluster in clusters:
            cluster_id = cluster['cluster_id']
            response_ids = cluster.get('response_ids', [])

            # Extract execution IDs from Pinecone vector IDs.
            execution_ids = []
            for rid in response_ids:
                if rid.startswith('resp_'):
                    execution_ids.append(rid[5:])
                else:
                    execution_ids.append(rid)

            if not execution_ids:
                continue

            # Count brand mentions in these executions.
            mentions = (
                CategoryBrandMention.objects.filter(
                    scan=scan,
                    execution_id__in=execution_ids,
                ).values_list('brand_name', flat=True)
            )

            for brand_name in mentions:
                brand_cluster_counts[brand_name][cluster_id] += 1

        # For each brand, pick the cluster with the most mentions.
        territory_map: Dict[str, Any] = {}
        for brand_name, cluster_counts in brand_cluster_counts.items():
            dominant_cluster = max(cluster_counts, key=cluster_counts.get)
            territory_map[brand_name] = {
                'dominant_cluster': dominant_cluster,
                'cluster_distribution': dict(cluster_counts),
            }

        return territory_map


# ══════════════════════════════════════════════════════════════════════════
# Module-level helpers
# ══════════════════════════════════════════════════════════════════════════

def _safe_stats(stats: dict) -> dict:
    """
    Produce a JSON-safe summary of phase stats for metadata storage.

    Strips error tracebacks (keeps only the first 200 chars of each error
    message) and converts non-serializable values.
    """
    safe = {}
    for key, value in stats.items():
        if key == 'errors' and isinstance(value, list):
            safe['error_count'] = len(value)
            safe['errors_preview'] = [str(e)[:200] for e in value[:5]]
        elif isinstance(value, (str, int, float, bool, type(None))):
            safe[key] = value
        elif isinstance(value, dict):
            safe[key] = _safe_stats(value)
        else:
            safe[key] = str(value)
    return safe
