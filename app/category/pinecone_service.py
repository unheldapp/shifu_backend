"""
Pinecone Vector Database Service for the Category Intelligence Engine.

Manages response embeddings and brand centroid vectors in Pinecone.
Provides semantic search over AI responses, brand positioning similarity,
and narrative cluster discovery.

Embedding model: text-embedding-3-small (1536 dimensions)
    Cost: ~$0.02 per 1M tokens (~3,000 pages of text per dollar)

Vector types stored:
    1. Response embeddings — one per CategoryScanExecution response
       id format: resp_{execution_id}
    2. Brand centroid embeddings — one per brand per scan
       id format: brand_{scan_id}_{brand_name_slug}
"""

import logging
import re
from typing import Optional

import numpy as np
from django.conf import settings
from django.utils.text import slugify

logger = logging.getLogger(__name__)

# ── Constants ────────────────────────────────────────────────────────────────
EMBEDDING_MODEL = 'text-embedding-3-small'
EMBEDDING_DIMENSIONS = 1536
PINECONE_UPSERT_BATCH_SIZE = 100
OPENAI_EMBEDDING_BATCH_SIZE = 100  # conservative; API supports up to 2048


class PineconeService:
    """
    Manages response embeddings and brand centroid vectors in Pinecone.

    All external clients (Pinecone, OpenAI) are initialized lazily so that
    importing this module never fails, even when credentials are absent.
    Methods degrade gracefully when Pinecone is not configured.
    """

    def __init__(self):
        """Initialize Pinecone client lazily."""
        self._index = None
        self._openai_client = None
        self._pinecone_client = None

    # ── Configuration helpers ────────────────────────────────────────────

    @staticmethod
    def _get_api_key() -> str:
        return getattr(settings, 'PINECONE_API_KEY', '') or ''

    @staticmethod
    def _get_index_name() -> str:
        return getattr(settings, 'PINECONE_INDEX_NAME', '') or 'category-intelligence'

    @staticmethod
    def _get_environment() -> str:
        return getattr(settings, 'PINECONE_ENVIRONMENT', '') or 'us-east-1'

    @staticmethod
    def _is_configured() -> bool:
        api_key = getattr(settings, 'PINECONE_API_KEY', '') or ''
        return bool(api_key and api_key != 'dummy-key-replace-me')

    # ── Lazy-initialized clients ─────────────────────────────────────────

    @property
    def index(self):
        """
        Lazy Pinecone index initialization.

        Creates the index if it does not already exist (serverless spec,
        cosine metric, 1536 dimensions for text-embedding-3-small).
        """
        if self._index is not None:
            return self._index

        if not self._is_configured():
            logger.warning(
                'Pinecone is not configured. Set PINECONE_API_KEY in your '
                'environment to enable vector storage.'
            )
            return None

        try:
            from pinecone import Pinecone, ServerlessSpec

            api_key = self._get_api_key()
            self._pinecone_client = Pinecone(api_key=api_key)

            index_name = self._get_index_name()
            existing_indexes = [
                idx.name for idx in self._pinecone_client.list_indexes()
            ]

            if index_name not in existing_indexes:
                logger.info(
                    'Creating Pinecone index "%s" (%d dimensions, cosine)',
                    index_name, EMBEDDING_DIMENSIONS,
                )
                self._pinecone_client.create_index(
                    name=index_name,
                    dimension=EMBEDDING_DIMENSIONS,
                    metric='cosine',
                    spec=ServerlessSpec(
                        cloud='aws',
                        region=self._get_environment(),
                    ),
                )

            self._index = self._pinecone_client.Index(index_name)
            logger.info('Pinecone index "%s" ready.', index_name)
            return self._index

        except Exception:
            logger.exception('Failed to initialize Pinecone index.')
            return None

    @property
    def openai_client(self):
        """Lazy OpenAI client for embeddings."""
        if self._openai_client is not None:
            return self._openai_client

        try:
            from openai import OpenAI

            api_key = getattr(settings, 'OPENAI_API_KEY', '') or ''
            if not api_key or api_key == 'dummy-key-replace-me':
                logger.warning(
                    'OpenAI API key is not configured. Embeddings will not '
                    'be available.'
                )
                return None

            kwargs = {'api_key': api_key}
            base_url = getattr(settings, 'OPENAI_BASE_URL', '')
            if base_url:
                kwargs['base_url'] = base_url

            self._openai_client = OpenAI(**kwargs)
            return self._openai_client

        except Exception:
            logger.exception('Failed to initialize OpenAI client.')
            return None

    # ── Embedding generation ─────────────────────────────────────────────

    def get_embedding(self, text: str) -> list[float]:
        """
        Get embedding vector for a single text.

        Uses OpenAI text-embedding-3-small (1536 dimensions).
        Cost: ~$0.02 / 1M tokens.

        Returns an empty list if the client is unavailable.
        """
        client = self.openai_client
        if client is None:
            logger.warning('OpenAI client unavailable; returning empty embedding.')
            return []

        # Truncate excessively long texts to stay within token limits.
        # text-embedding-3-small has an 8191-token context window;
        # a rough heuristic is ~4 chars per token, so cap at ~30k chars.
        max_chars = 30_000
        if len(text) > max_chars:
            text = text[:max_chars]
            logger.debug('Truncated text to %d chars for embedding.', max_chars)

        try:
            response = client.embeddings.create(
                model=EMBEDDING_MODEL,
                input=text,
            )
            return response.data[0].embedding
        except Exception:
            logger.exception('Failed to generate embedding for text (len=%d).', len(text))
            return []

    def get_embeddings_batch(
        self, texts: list[str], batch_size: int = OPENAI_EMBEDDING_BATCH_SIZE
    ) -> list[list[float]]:
        """
        Get embeddings for multiple texts in batches.

        OpenAI supports up to 2048 inputs per request; we default to 100
        to limit memory and keep requests small.

        Returns a list of embedding vectors in the same order as *texts*.
        On failure for a batch, returns zero-vectors for those entries.
        """
        client = self.openai_client
        if client is None:
            logger.warning('OpenAI client unavailable; returning empty embeddings.')
            return [[] for _ in texts]

        max_chars = 30_000
        sanitised = [t[:max_chars] for t in texts]

        all_embeddings: list[list[float]] = []

        for start in range(0, len(sanitised), batch_size):
            batch = sanitised[start:start + batch_size]
            try:
                response = client.embeddings.create(
                    model=EMBEDDING_MODEL,
                    input=batch,
                )
                # OpenAI returns embeddings sorted by index; order is preserved.
                batch_embeddings = [item.embedding for item in response.data]
                all_embeddings.extend(batch_embeddings)
                logger.debug(
                    'Embedded batch %d-%d (%d texts).',
                    start, start + len(batch), len(batch),
                )
            except Exception:
                logger.exception(
                    'Failed to embed batch %d-%d; filling with empty vectors.',
                    start, start + len(batch),
                )
                all_embeddings.extend([[] for _ in batch])

        return all_embeddings

    # ── Vector storage ───────────────────────────────────────────────────

    @staticmethod
    def _make_response_id(execution_id: str) -> str:
        return f'resp_{execution_id}'

    @staticmethod
    def _make_brand_centroid_id(scan_id: str, brand_name: str) -> str:
        return f'brand_{scan_id}_{slugify(brand_name)}'

    @staticmethod
    def _namespace_for(category_id: Optional[int] = None) -> str:
        """
        Pinecone namespace scoped to a category.

        Using namespaces keeps vectors partitioned per category so that
        queries within a category are faster and cleanup is straightforward.
        """
        if category_id is not None:
            return f'category-{category_id}'
        return ''

    def store_response_embedding(
        self, execution_id: str, text: str, metadata: dict
    ) -> str:
        """
        Compute and store embedding for a single response.

        Args:
            execution_id: Unique identifier for the CategoryScanExecution.
            text: The response text to embed.
            metadata: Must include at minimum ``category_id``.  Recommended
                keys: category_id, scan_id, prompt_stage, prompt_dimension,
                prompt_intent.

        Returns:
            The Pinecone vector ID, or an empty string on failure.
        """
        idx = self.index
        if idx is None:
            logger.warning('Pinecone index unavailable; skipping store.')
            return ''

        embedding = self.get_embedding(text)
        if not embedding:
            return ''

        vector_id = self._make_response_id(execution_id)
        namespace = self._namespace_for(metadata.get('category_id'))

        # Ensure metadata values are Pinecone-safe (str, int, float, bool, list[str])
        safe_metadata = self._sanitise_metadata(metadata)

        try:
            idx.upsert(
                vectors=[(vector_id, embedding, safe_metadata)],
                namespace=namespace,
            )
            logger.debug('Stored response embedding %s in namespace "%s".', vector_id, namespace)
            return vector_id
        except Exception:
            logger.exception('Failed to upsert response embedding %s.', vector_id)
            return ''

    def store_response_embeddings_batch(self, items: list[dict]) -> list[str]:
        """
        Batch store response embeddings.

        Args:
            items: List of dicts, each with keys:
                - execution_id (str)
                - text (str)
                - metadata (dict) — must include ``category_id``

        Returns:
            List of Pinecone vector IDs (empty string for failures).

        Upserts in batches of 100 to respect Pinecone limits.
        """
        idx = self.index
        if idx is None:
            logger.warning('Pinecone index unavailable; skipping batch store.')
            return ['' for _ in items]

        if not items:
            return []

        # 1. Compute all embeddings in batches.
        texts = [item['text'] for item in items]
        embeddings = self.get_embeddings_batch(texts)

        # 2. Build upsert tuples grouped by namespace.
        # All items in a single call are expected to belong to one category,
        # but handle mixed categories just in case.
        namespace_groups: dict[str, list[tuple]] = {}
        vector_ids: list[str] = []

        for item, emb in zip(items, embeddings):
            if not emb:
                vector_ids.append('')
                continue

            vid = self._make_response_id(item['execution_id'])
            vector_ids.append(vid)
            ns = self._namespace_for(item['metadata'].get('category_id'))
            safe_meta = self._sanitise_metadata(item['metadata'])

            namespace_groups.setdefault(ns, []).append((vid, emb, safe_meta))

        # 3. Upsert each namespace group in batches of PINECONE_UPSERT_BATCH_SIZE.
        for ns, vectors in namespace_groups.items():
            for start in range(0, len(vectors), PINECONE_UPSERT_BATCH_SIZE):
                batch = vectors[start:start + PINECONE_UPSERT_BATCH_SIZE]
                try:
                    idx.upsert(vectors=batch, namespace=ns)
                    logger.debug(
                        'Upserted batch of %d vectors to namespace "%s".',
                        len(batch), ns,
                    )
                except Exception:
                    logger.exception(
                        'Failed to upsert batch %d-%d to namespace "%s".',
                        start, start + len(batch), ns,
                    )
                    # Mark these vector IDs as failed.
                    failed_ids = {v[0] for v in batch}
                    vector_ids = [
                        '' if vid in failed_ids else vid for vid in vector_ids
                    ]

        succeeded = sum(1 for v in vector_ids if v)
        logger.info(
            'Batch store complete: %d/%d vectors stored successfully.',
            succeeded, len(items),
        )
        return vector_ids

    # ── Brand centroid computation ───────────────────────────────────────

    def compute_brand_centroid(
        self, scan_id: str, brand_name: str, execution_ids: list[str],
        metadata: Optional[dict] = None,
    ) -> str:
        """
        Compute brand centroid by averaging response embeddings where the
        brand was mentioned.

        Fetches vectors from Pinecone by their IDs, averages them
        component-wise, and stores the resulting centroid as a new vector.

        Args:
            scan_id: The scan identifier.
            brand_name: Human-readable brand name.
            execution_ids: List of execution IDs whose responses mentioned
                the brand.
            metadata: Optional extra metadata to store on the centroid.

        Returns:
            The centroid vector ID, or an empty string on failure.
        """
        idx = self.index
        if idx is None:
            logger.warning('Pinecone index unavailable; skipping centroid.')
            return ''

        if not execution_ids:
            logger.warning('No execution IDs provided for brand centroid "%s".', brand_name)
            return ''

        # Determine namespace from metadata or first execution.
        category_id = (metadata or {}).get('category_id')
        namespace = self._namespace_for(category_id)

        # Fetch vectors in batches (Pinecone fetch supports up to 1000 IDs).
        vector_ids = [self._make_response_id(eid) for eid in execution_ids]
        all_vectors: list[list[float]] = []

        fetch_batch_size = 1000
        for start in range(0, len(vector_ids), fetch_batch_size):
            batch_ids = vector_ids[start:start + fetch_batch_size]
            try:
                fetch_result = idx.fetch(ids=batch_ids, namespace=namespace)
                for vid in batch_ids:
                    vec_data = fetch_result.vectors.get(vid)
                    if vec_data is not None:
                        all_vectors.append(vec_data.values)
            except Exception:
                logger.exception(
                    'Failed to fetch vectors for centroid (batch %d-%d).',
                    start, start + len(batch_ids),
                )

        if not all_vectors:
            logger.warning(
                'No vectors retrieved for brand centroid "%s" (scan %s). '
                '%d IDs requested.',
                brand_name, scan_id, len(vector_ids),
            )
            return ''

        # Compute component-wise average.
        centroid = np.mean(all_vectors, axis=0).tolist()

        # Build centroid metadata.
        centroid_meta = {
            'type': 'brand_centroid',
            'scan_id': str(scan_id),
            'brand_name': brand_name,
            'component_count': len(all_vectors),
        }
        if category_id is not None:
            centroid_meta['category_id'] = int(category_id)
        if metadata:
            for key in ('mention_rate', 'first_mention_share', 'sov'):
                if key in metadata:
                    centroid_meta[key] = float(metadata[key])

        centroid_id = self._make_brand_centroid_id(scan_id, brand_name)

        try:
            idx.upsert(
                vectors=[(centroid_id, centroid, centroid_meta)],
                namespace=namespace,
            )
            logger.info(
                'Stored brand centroid "%s" (averaged %d vectors) in namespace "%s".',
                centroid_id, len(all_vectors), namespace,
            )
            return centroid_id
        except Exception:
            logger.exception('Failed to upsert brand centroid %s.', centroid_id)
            return ''

    # ── Semantic search ──────────────────────────────────────────────────

    def find_similar_responses(
        self,
        query_text: str,
        category_id: int = None,
        top_k: int = 20,
        filter_dict: dict = None,
    ) -> list[dict]:
        """
        Find similar responses using cosine similarity.

        Args:
            query_text: The query to embed and search for.
            category_id: If provided, restricts search to this category's
                namespace.
            top_k: Maximum number of results.
            filter_dict: Optional Pinecone metadata filter (e.g.
                ``{"prompt_stage": "awareness"}``).

        Returns:
            List of ``{"id": str, "score": float, "metadata": dict}``.
        """
        idx = self.index
        if idx is None:
            logger.warning('Pinecone index unavailable; returning empty results.')
            return []

        embedding = self.get_embedding(query_text)
        if not embedding:
            return []

        namespace = self._namespace_for(category_id)

        # Build Pinecone filter. Exclude brand centroids from response queries.
        pine_filter = {'type': {'$ne': 'brand_centroid'}}
        if filter_dict:
            pine_filter.update(filter_dict)

        try:
            results = idx.query(
                vector=embedding,
                top_k=top_k,
                namespace=namespace,
                filter=pine_filter,
                include_metadata=True,
            )
            return [
                {
                    'id': match.id,
                    'score': float(match.score),
                    'metadata': match.metadata or {},
                }
                for match in results.matches
            ]
        except Exception:
            logger.exception('Pinecone query failed for similar responses.')
            return []

    def find_similar_brands(
        self, brand_name: str, scan_id: str, top_k: int = 10,
        category_id: int = None,
    ) -> list[dict]:
        """
        Find brands with similar positioning by centroid similarity.

        Fetches the brand's centroid vector and queries for the nearest
        brand centroid vectors in the same namespace.

        Args:
            brand_name: The brand whose centroid to use as query.
            scan_id: Scan ID to scope the centroid lookup.
            top_k: Maximum number of similar brands to return.
            category_id: Category for namespace scoping.

        Returns:
            List of ``{"brand_name": str, "similarity_score": float,
            "metadata": dict}``.
        """
        idx = self.index
        if idx is None:
            logger.warning('Pinecone index unavailable; returning empty results.')
            return []

        centroid_id = self._make_brand_centroid_id(scan_id, brand_name)
        namespace = self._namespace_for(category_id)

        # Fetch the brand's centroid vector.
        try:
            fetch_result = idx.fetch(ids=[centroid_id], namespace=namespace)
            vec_data = fetch_result.vectors.get(centroid_id)
            if vec_data is None:
                logger.warning(
                    'Centroid not found for brand "%s" (scan %s).',
                    brand_name, scan_id,
                )
                return []
            query_vector = vec_data.values
        except Exception:
            logger.exception('Failed to fetch centroid for brand "%s".', brand_name)
            return []

        # Query for similar brand centroids.
        pine_filter = {'type': 'brand_centroid'}

        try:
            results = idx.query(
                vector=query_vector,
                top_k=top_k + 1,  # +1 because the query brand itself will match
                namespace=namespace,
                filter=pine_filter,
                include_metadata=True,
            )
            similar = []
            for match in results.matches:
                # Skip the brand itself.
                if match.id == centroid_id:
                    continue
                similar.append({
                    'brand_name': (match.metadata or {}).get('brand_name', match.id),
                    'similarity_score': float(match.score),
                    'metadata': match.metadata or {},
                })
            return similar[:top_k]
        except Exception:
            logger.exception('Pinecone query failed for similar brands.')
            return []

    # ── Narrative clustering ─────────────────────────────────────────────

    def get_narrative_clusters(
        self,
        category_id: int,
        scan_id: str = None,
        n_clusters: int = 6,
    ) -> list[dict]:
        """
        Cluster response embeddings to discover narrative territories.

        Uses sklearn KMeans on vectors fetched from Pinecone. For V1 this
        runs locally; a future version may use Pinecone's server-side
        capabilities.

        Args:
            category_id: Category whose responses to cluster.
            scan_id: Optional scan ID to restrict to a single scan.
            n_clusters: Number of clusters (default 6).

        Returns:
            List of dicts::

                {
                    "cluster_id": int,
                    "centroid": list[float],
                    "response_ids": list[str],
                    "size": int,
                }

        Returns an empty list if sklearn is not installed or there are
        insufficient vectors.
        """
        try:
            from sklearn.cluster import KMeans
        except ImportError:
            logger.warning(
                'scikit-learn is not installed; narrative clustering is '
                'unavailable. Install it with: pip install scikit-learn'
            )
            return []

        idx = self.index
        if idx is None:
            logger.warning('Pinecone index unavailable; cannot cluster.')
            return []

        namespace = self._namespace_for(category_id)

        # Build filter to fetch only response embeddings (exclude centroids).
        pine_filter = {'type': {'$ne': 'brand_centroid'}}
        if scan_id:
            pine_filter['scan_id'] = str(scan_id)

        # Use a high-dimensional zero vector as a neutral query to retrieve
        # a large sample of vectors.  Cosine similarity against zero is
        # undefined, so we use a unit vector along the first axis.
        dummy_query = [0.0] * EMBEDDING_DIMENSIONS
        dummy_query[0] = 1.0

        max_vectors = 10_000  # cap to keep local clustering tractable

        try:
            results = idx.query(
                vector=dummy_query,
                top_k=max_vectors,
                namespace=namespace,
                filter=pine_filter,
                include_values=True,
                include_metadata=True,
            )
        except Exception:
            logger.exception('Failed to fetch vectors for clustering.')
            return []

        if not results.matches:
            logger.info('No response vectors found for category %d.', category_id)
            return []

        ids = [m.id for m in results.matches]
        vectors = np.array([m.values for m in results.matches])

        # Reduce n_clusters if we have fewer samples.
        effective_k = min(n_clusters, len(ids))
        if effective_k < 2:
            logger.info('Too few vectors (%d) for meaningful clustering.', len(ids))
            return [{
                'cluster_id': 0,
                'centroid': vectors.mean(axis=0).tolist(),
                'response_ids': ids,
                'size': len(ids),
            }]

        logger.info(
            'Running KMeans clustering (k=%d) on %d vectors for category %d.',
            effective_k, len(ids), category_id,
        )

        kmeans = KMeans(n_clusters=effective_k, random_state=42, n_init=10)
        labels = kmeans.fit_predict(vectors)

        clusters: list[dict] = []
        for cluster_idx in range(effective_k):
            member_mask = labels == cluster_idx
            member_ids = [ids[i] for i, m in enumerate(member_mask) if m]
            clusters.append({
                'cluster_id': cluster_idx,
                'centroid': kmeans.cluster_centers_[cluster_idx].tolist(),
                'response_ids': member_ids,
                'size': len(member_ids),
            })

        # Sort clusters by size descending (largest narrative territory first).
        clusters.sort(key=lambda c: c['size'], reverse=True)
        logger.info(
            'Clustering complete: %d clusters, sizes: %s',
            len(clusters), [c['size'] for c in clusters],
        )
        return clusters

    # ── Narrative gap analysis ───────────────────────────────────────────

    def compute_narrative_gap(
        self, brand_centroid_id: str, category_centroid: list[float],
        category_id: int = None,
    ) -> float:
        """
        Compute distance between a brand centroid and the category centroid.

        Returns cosine distance: 0.0 = perfectly aligned, 1.0 = completely
        different.  Returns -1.0 on error.

        Args:
            brand_centroid_id: Pinecone vector ID for the brand centroid.
            category_centroid: Pre-computed category centroid vector.
            category_id: Category for namespace scoping.
        """
        idx = self.index
        if idx is None:
            logger.warning('Pinecone index unavailable; cannot compute gap.')
            return -1.0

        namespace = self._namespace_for(category_id)

        try:
            fetch_result = idx.fetch(ids=[brand_centroid_id], namespace=namespace)
            vec_data = fetch_result.vectors.get(brand_centroid_id)
            if vec_data is None:
                logger.warning('Brand centroid %s not found.', brand_centroid_id)
                return -1.0
            brand_vector = np.array(vec_data.values)
        except Exception:
            logger.exception('Failed to fetch brand centroid %s.', brand_centroid_id)
            return -1.0

        cat_vector = np.array(category_centroid)

        # Cosine similarity = dot(a, b) / (||a|| * ||b||)
        # Cosine distance = 1 - cosine_similarity
        norm_brand = np.linalg.norm(brand_vector)
        norm_cat = np.linalg.norm(cat_vector)

        if norm_brand == 0.0 or norm_cat == 0.0:
            logger.warning('Zero-norm vector encountered in gap computation.')
            return 1.0

        cosine_sim = float(np.dot(brand_vector, cat_vector) / (norm_brand * norm_cat))
        cosine_dist = 1.0 - cosine_sim

        # Clamp to [0, 1] to handle floating point rounding.
        return max(0.0, min(1.0, cosine_dist))

    # ── Cleanup & administration ─────────────────────────────────────────

    def delete_scan_vectors(self, scan_id: str, category_id: int = None):
        """
        Delete all vectors associated with a scan (for cleanup / re-run).

        Uses metadata filter deletion if supported, otherwise falls back
        to listing and deleting by ID.

        Args:
            scan_id: The scan whose vectors should be removed.
            category_id: Category for namespace scoping.
        """
        idx = self.index
        if idx is None:
            logger.warning('Pinecone index unavailable; cannot delete.')
            return

        namespace = self._namespace_for(category_id)

        try:
            # Pinecone serverless supports delete with metadata filter.
            idx.delete(
                filter={'scan_id': str(scan_id)},
                namespace=namespace,
            )
            logger.info(
                'Deleted vectors for scan %s in namespace "%s".',
                scan_id, namespace,
            )
        except Exception as exc:
            # Some Pinecone tiers don't support filter-based delete.
            # Fall back to query + delete by IDs.
            logger.warning(
                'Filter-based delete failed (%s); falling back to '
                'query-and-delete.', exc,
            )
            self._delete_scan_vectors_fallback(scan_id, namespace)

    def _delete_scan_vectors_fallback(self, scan_id: str, namespace: str):
        """
        Fallback: query for all vectors with scan_id, then delete by ID.
        """
        idx = self.index
        if idx is None:
            return

        dummy_query = [0.0] * EMBEDDING_DIMENSIONS
        dummy_query[0] = 1.0

        try:
            results = idx.query(
                vector=dummy_query,
                top_k=10_000,
                namespace=namespace,
                filter={'scan_id': str(scan_id)},
                include_values=False,
                include_metadata=False,
            )
            ids_to_delete = [m.id for m in results.matches]
            if not ids_to_delete:
                logger.info('No vectors found for scan %s.', scan_id)
                return

            # Delete in batches of 1000 (Pinecone limit).
            for start in range(0, len(ids_to_delete), 1000):
                batch = ids_to_delete[start:start + 1000]
                idx.delete(ids=batch, namespace=namespace)

            logger.info(
                'Deleted %d vectors for scan %s (fallback method).',
                len(ids_to_delete), scan_id,
            )
        except Exception:
            logger.exception(
                'Fallback delete also failed for scan %s.', scan_id,
            )

    def get_index_stats(self) -> dict:
        """
        Get Pinecone index statistics.

        Returns a dict with keys like ``total_vector_count``,
        ``namespaces``, ``dimension``, etc.  Returns an empty dict if
        the index is unavailable.
        """
        idx = self.index
        if idx is None:
            logger.warning('Pinecone index unavailable; returning empty stats.')
            return {}

        try:
            stats = idx.describe_index_stats()
            return {
                'total_vector_count': stats.total_vector_count,
                'dimension': stats.dimension,
                'namespaces': {
                    ns: {'vector_count': ns_stats.vector_count}
                    for ns, ns_stats in (stats.namespaces or {}).items()
                },
                'index_fullness': getattr(stats, 'index_fullness', None),
            }
        except Exception:
            logger.exception('Failed to get Pinecone index stats.')
            return {}

    # ── Internal helpers ─────────────────────────────────────────────────

    @staticmethod
    def _sanitise_metadata(metadata: dict) -> dict:
        """
        Ensure all metadata values are types Pinecone accepts:
        str, int, float, bool, or list[str].

        Converts Decimals to float, UUIDs to str, and drops None values.
        """
        from decimal import Decimal as DecimalType

        clean = {}
        for key, value in metadata.items():
            if value is None:
                continue
            if isinstance(value, (str, int, float, bool)):
                clean[key] = value
            elif isinstance(value, DecimalType):
                clean[key] = float(value)
            elif isinstance(value, list):
                clean[key] = [str(v) for v in value]
            else:
                # Convert anything else to string (e.g. UUID, datetime).
                clean[key] = str(value)
        return clean
