"""
Multi-Tenant ChromaDB Vector Store Adapter for BudgetBot.
Implements ADR 0004 (Incremental Re-indexing) and ADR 0007 (Multi-User Vector Isolation).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import chromadb
from chromadb.api.models.Collection import Collection

from pfm_rag.adapters.providers import EmbeddingProvider
from pfm_rag.schema import AggregatedChunk

logger = logging.getLogger(__name__)


class VectorDimensionMismatchError(RuntimeError):
    """Raised when the active embedding dimension differs from an existing ChromaDB collection."""


def _is_dimension_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "dimension" in msg or "dimensionality" in msg


def _is_hnsw_internal_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return (
        "error finding id" in msg
        or "error executing plan" in msg
        or type(exc).__name__ == "InternalError"
    )


class VectorStoreAdapter(ABC):
    @abstractmethod
    def upsert_chunks(self, user_id: str, chunks: List[AggregatedChunk]) -> None:
        pass

    @abstractmethod
    def query(
        self,
        user_id: str,
        query_text: str,
        top_k: int = 4,
        category: Optional[str] = None,
        period: Optional[str] = None,
        categories: Optional[List[str]] = None,
        query_embedding: Optional[List[float]] = None,
    ) -> List[AggregatedChunk]:
        pass

    @abstractmethod
    def delete_chunk(self, user_id: str, chunk_id: str) -> None:
        pass

    def delete_user_chunks(self, user_id: str) -> None:
        return None

    def delete_period_chunks(self, user_id: str, period: str) -> None:
        self.delete_chunk(user_id, f"{user_id}:{period}:overview")

    def delete_stale_chunks(self, user_id: str, keep_chunk_ids: List[str], keep_tx_chunk_ids: List[str]) -> None:
        return None

    def has_user_chunks(self, user_id: str) -> bool:
        return False

    def has_user_tx_chunks(self, user_id: str) -> bool:
        return False

    def upsert_transaction_chunks(self, user_id: str, chunks: List[AggregatedChunk]) -> None:
        return None

    def update_transaction_chunk_category(
        self,
        user_id: str,
        transaction_id: str,
        new_category: str,
        new_document: Optional[str] = None,
    ) -> None:
        return None

    def delete_transaction_chunk(self, user_id: str, transaction_id: str) -> None:
        return None

    def query_transactions(
        self,
        user_id: str,
        query_text: str,
        top_k: int = 25,
        category: Optional[str] = None,
        categories: Optional[List[str]] = None,
        period: Optional[str] = None,
        periods: Optional[List[str]] = None,
        max_distance: Optional[float] = 0.55,
        query_embedding: Optional[List[float]] = None,
    ) -> List[Tuple[str, float]]:
        return []


class ChromaVectorAdapter(VectorStoreAdapter):
    """
    ChromaDB vector store adapter enforcing strict non-bypassable user_id scoping.
    """

    def __init__(
        self,
        embedding_provider: EmbeddingProvider,
        collection_name: str = "pfm_aggregated_chunks",
        persist_directory: Optional[str] = None,
        on_reset: Optional[Any] = None,
    ):
        self.embedding_provider = embedding_provider
        self._on_reset = on_reset
        self.collection_name = collection_name
        if persist_directory:
            Path(persist_directory).expanduser().resolve().mkdir(parents=True, exist_ok=True)
            self.client = chromadb.PersistentClient(path=persist_directory)
        else:
            self.client = chromadb.Client()

        self.collection: Collection = self.client.get_or_create_collection(
            name=collection_name,
            metadata={"hnsw:space": "cosine"},
        )
        self.tx_collection_name = f"{collection_name}_txns"
        self.tx_collection: Collection = self.client.get_or_create_collection(
            name=self.tx_collection_name,
            metadata={"hnsw:space": "cosine"},
        )

    def reset_collection(self) -> None:
        """Drops and recreates both aggregated and transaction ChromaDB collections."""
        for cname in (self.collection_name, self.tx_collection_name):
            try:
                self.client.delete_collection(name=cname)
            except Exception:
                pass
        self.collection = self.client.get_or_create_collection(
            name=self.collection_name,
            metadata={"hnsw:space": "cosine"},
        )
        self.tx_collection = self.client.get_or_create_collection(
            name=self.tx_collection_name,
            metadata={"hnsw:space": "cosine"},
        )
        if callable(self._on_reset):
            try:
                self._on_reset()
            except Exception as exc:
                logger.debug("on_reset callback failed: %s", exc)

    def upsert_chunks(self, user_id: str, chunks: List[AggregatedChunk]) -> None:
        if not chunks:
            return

        for c in chunks:
            if c.user_id != user_id:
                raise ValueError(
                    f"Chunk '{c.id}' belongs to user '{c.user_id}', expected '{user_id}'."
                )

        texts = [c.text_content for c in chunks]
        embeddings = self.embedding_provider.embed_batch(texts)
        ids = [c.id for c in chunks]

        emb_model_name = str(
            getattr(self.embedding_provider, "resolved_model_name", None)
            or getattr(self.embedding_provider, "model", None)
            or getattr(self.embedding_provider, "model_name", None)
            or ""
        ).strip()
        metadatas = [
            {
                "user_id": user_id,  # Mandatory tenant isolation
                "period": c.period,
                "chunk_type": c.chunk_type,
                "category": c.category or "none",
                "metrics_json": json.dumps(c.metrics, ensure_ascii=False),
                "transaction_ids": json.dumps(c.transaction_ids),
                "embedding_model": emb_model_name,
            }
            for c in chunks
        ]

        try:
            self.collection.upsert(
                ids=ids,
                embeddings=embeddings,
                documents=texts,
                metadatas=metadatas,
            )
        except Exception as exc:
            if _is_dimension_error(exc):
                logger.warning(
                    "ChromaDB embedding dimension mismatch during upsert (%s). "
                    "Resetting collection '%s' for the new embedding model.",
                    exc,
                    self.collection_name,
                )
                self.reset_collection()
                self.collection.upsert(
                    ids=ids,
                    embeddings=embeddings,
                    documents=texts,
                    metadatas=metadatas,
                )
            else:
                raise

    def _fallback_cosine_query(
        self,
        collection: Collection,
        query_embedding: List[float],
        where_filter: Dict[str, Any],
        top_k: int,
    ) -> Dict[str, Any]:
        """
        Deterministic metadata-filtered cosine distance scan using `collection.get(...)`
        as a safe fallback when Chroma 1.5.x Rust HNSW raises InternalError after deletes.
        """
        need_reembed = False
        try:
            raw = collection.get(
                where=where_filter,
                include=["metadatas", "documents", "embeddings"],
            )
        except Exception as exc:
            if _is_hnsw_internal_error(exc):
                logger.warning(
                    "ChromaDB get(..., embeddings) also hit HNSW InternalError (%s); "
                    "retrying metadata/document scan without stored HNSW embeddings.",
                    exc,
                )
                raw = collection.get(
                    where=where_filter,
                    include=["metadatas", "documents"],
                )
                need_reembed = True
            else:
                raise

        ids = list((raw or {}).get("ids") or [])
        if not ids:
            return {"ids": [[]], "documents": [[]], "metadatas": [[]], "distances": [[]]}

        docs = list((raw or {}).get("documents") or [""] * len(ids))
        metas = list((raw or {}).get("metadatas") or [{} for _ in ids])
        raw_embs = (raw or {}).get("embeddings")
        embs: List[Any] = list(raw_embs) if raw_embs is not None else []

        if need_reembed:
            reembed_limit = min(len(docs), max(64, top_k))
            try:
                embs = self.embedding_provider.embed_batch(
                    [str(d or "") for d in docs[:reembed_limit]]
                )
            except Exception as emb_exc:
                logger.debug("Fallback re-embedding skipped: %s", emb_exc)
                embs = []

        q_vec = [float(x) for x in query_embedding]
        q_dim = len(q_vec)
        q_norm = sum(x * x for x in q_vec) ** 0.5

        scored: List[Tuple[float, str, str, Dict[str, Any]]] = []
        for idx, cid in enumerate(ids):
            doc = docs[idx] if idx < len(docs) else ""
            meta = metas[idx] if idx < len(metas) and metas[idx] is not None else {}
            emb = embs[idx] if idx < len(embs) else None
            if emb is None:
                dist = 1.0
            else:
                e_vec = [float(x) for x in emb]
                if len(e_vec) != q_dim:
                    self.reset_collection()
                    raise VectorDimensionMismatchError(
                        "Embedding dimension mismatch detected during fallback scan."
                    )
                e_norm = sum(x * x for x in e_vec) ** 0.5
                if q_norm > 0.0 and e_norm > 0.0:
                    dot = sum(a * b for a, b in zip(q_vec, e_vec))
                    cosine_sim = max(-1.0, min(1.0, dot / (q_norm * e_norm)))
                    dist = 1.0 - cosine_sim
                else:
                    dist = 1.0
            scored.append((dist, str(cid), str(doc or ""), dict(meta)))

        scored.sort(key=lambda item: item[0])
        top = scored[: max(1, top_k)]
        return {
            "ids": [[item[1] for item in top]],
            "documents": [[item[2] for item in top]],
            "metadatas": [[item[3] for item in top]],
            "distances": [[item[0] for item in top]],
        }

    def query(
        self,
        user_id: str,
        query_text: str,
        top_k: int = 4,
        category: Optional[str] = None,
        period: Optional[str] = None,
        categories: Optional[List[str]] = None,
        query_embedding: Optional[List[float]] = None,
    ) -> List[AggregatedChunk]:
        if self.collection.count() == 0:
            return []

        if query_embedding is None:
            query_embedding = self.embedding_provider.embed_text(query_text)

        # Enforce non-bypassable user_id tenant partition
        conditions: List[Dict[str, Any]] = [{"user_id": user_id}]

        target_cats: List[str] = []
        if categories:
            for c in categories:
                if c and c not in target_cats:
                    target_cats.append(c)
        if category and category not in target_cats:
            target_cats.append(category)

        if len(target_cats) == 1:
            conditions.append({"category": target_cats[0]})
        elif len(target_cats) > 1:
            conditions.append({"category": {"$in": target_cats}})

        if period:
            conditions.append({"period": period})

        where_filter: Dict[str, Any] = (
            {"$and": conditions} if len(conditions) > 1 else {"user_id": user_id}
        )

        # Cap n_results to the exact count of metadata-matching chunks (prevents Chroma 1.5.x
        # Rust HNSW InternalError when n_results exceeds matching documents for a where filter).
        try:
            matched_meta = self.collection.get(where=where_filter, include=[])
            matched_count = len((matched_meta or {}).get("ids") or [])
        except Exception:
            matched_count = self.collection.count()

        effective_top_k = min(top_k, matched_count)
        if effective_top_k <= 0:
            return []

        try:
            res = self.collection.query(
                query_embeddings=[query_embedding],
                n_results=effective_top_k,
                where=where_filter,
            )
        except Exception as exc:
            if _is_dimension_error(exc):
                logger.warning(
                    "ChromaDB embedding dimension mismatch during query (%s). "
                    "Resetting collection '%s' so the caller can auto-reindex.",
                    exc,
                    self.collection_name,
                )
                self.reset_collection()
                raise VectorDimensionMismatchError(str(exc)) from exc
            if _is_hnsw_internal_error(exc):
                logger.warning(
                    "ChromaDB HNSW InternalError during query on '%s' (%s); "
                    "falling back to deterministic cosine scan.",
                    self.collection_name,
                    exc,
                )
                res = self._fallback_cosine_query(
                    self.collection, query_embedding, where_filter, effective_top_k
                )
            else:
                raise

        results: List[AggregatedChunk] = []
        if not res or not res["ids"] or not res["ids"][0]:
            return results

        ids = res["ids"][0]
        docs = res["documents"][0]
        metadatas = res["metadatas"][0]

        for cid, doc, meta in zip(ids, docs, metadatas):
            metrics = json.loads(meta.get("metrics_json", "{}"))
            tx_ids = json.loads(meta.get("transaction_ids", "[]"))
            results.append(
                AggregatedChunk(
                    id=cid,
                    user_id=meta["user_id"],
                    chunk_type=meta["chunk_type"],
                    period=meta["period"],
                    category=meta["category"] if meta["category"] != "none" else None,
                    text_content=doc,
                    metrics=metrics,
                    transaction_ids=tx_ids,
                )
            )

        return results

    def delete_chunk(self, user_id: str, chunk_id: str) -> None:
        self.collection.delete(
            ids=[chunk_id],
            where={"user_id": user_id},
        )

    def delete_user_chunks(self, user_id: str) -> None:
        for coll in (self.collection, self.tx_collection):
            try:
                if coll.count() > 0:
                    coll.delete(where={"user_id": user_id})
            except Exception as exc:
                logger.debug("Non-fatal delete_user_chunks error: %s", exc)

    def delete_period_chunks(self, user_id: str, period: str) -> None:
        try:
            if self.collection.count() > 0:
                self.collection.delete(
                    where={"$and": [{"user_id": user_id}, {"period": period}]}
                )
        except Exception as exc:
            logger.debug("Non-fatal delete_period_chunks error for %s/%s: %s", user_id, period, exc)

    def delete_stale_chunks(
        self,
        user_id: str,
        keep_chunk_ids: List[str],
        keep_tx_chunk_ids: List[str],
    ) -> None:
        keep_agg = set(keep_chunk_ids)
        keep_tx = set(keep_tx_chunk_ids)
        for coll, keep_set in ((self.collection, keep_agg), (self.tx_collection, keep_tx)):
            try:
                if coll.count() == 0:
                    continue
                existing = coll.get(where={"user_id": user_id}, include=[])
                existing_ids = list((existing or {}).get("ids") or [])
                stale = [cid for cid in existing_ids if cid not in keep_set]
                if stale:
                    coll.delete(ids=stale, where={"user_id": user_id})
            except Exception as exc:
                logger.debug("Non-fatal delete_stale_chunks error for %s: %s", user_id, exc)

    def has_user_chunks(self, user_id: str) -> bool:
        if self.collection.count() == 0:
            return False
        res = self.collection.get(where={"user_id": user_id}, limit=1, include=[])
        return bool(res and res.get("ids"))

    def has_user_tx_chunks(self, user_id: str) -> bool:
        if self.tx_collection.count() == 0:
            return False
        res = self.tx_collection.get(where={"user_id": user_id}, limit=1, include=[])
        return bool(res and res.get("ids"))

    def upsert_transaction_chunks(self, user_id: str, chunks: List[AggregatedChunk]) -> None:
        """Upserts transaction/merchant-level chunks into the isolated transaction collection."""
        if not chunks:
            return

        for c in chunks:
            if c.user_id != user_id:
                raise ValueError(
                    f"Transaction chunk '{c.id}' belongs to user '{c.user_id}', expected '{user_id}'."
                )

        texts = [c.text_content for c in chunks]
        embeddings = self.embedding_provider.embed_batch(texts)
        ids = [c.id for c in chunks]
        metadatas = [
            {
                "user_id": user_id,
                "period": c.period,
                "chunk_type": "transaction",
                "category": c.category or "none",
                "transaction_id": c.transaction_ids[0] if c.transaction_ids else c.id,
                "amount": float(c.metrics.get("amount", 0.0)),
                "is_income": bool(c.metrics.get("is_income", False)),
            }
            for c in chunks
        ]

        try:
            self.tx_collection.upsert(
                ids=ids,
                embeddings=embeddings,
                documents=texts,
                metadatas=metadatas,
            )
        except Exception as exc:
            if _is_dimension_error(exc):
                logger.warning(
                    "ChromaDB embedding dimension mismatch during tx upsert (%s). Resetting collections.",
                    exc,
                )
                self.reset_collection()
                self.tx_collection.upsert(
                    ids=ids,
                    embeddings=embeddings,
                    documents=texts,
                    metadatas=metadatas,
                )
            else:
                raise

    def update_transaction_chunk_category(
        self,
        user_id: str,
        transaction_id: str,
        new_category: str,
        new_document: Optional[str] = None,
        is_income: Optional[bool] = None,
    ) -> None:
        """Updates metadata category/is_income and re-embeds document text when provided."""
        if self.tx_collection.count() == 0:
            return
        cid = f"{user_id}:tx:{transaction_id}"
        try:
            existing = self.tx_collection.get(
                ids=[cid],
                where={"user_id": user_id},
                include=["metadatas", "embeddings"],
            )
            if not existing or not existing.get("ids"):
                return
            meta = dict((existing.get("metadatas") or [{}])[0] or {})
            meta["category"] = new_category or "none"
            if is_income is not None:
                meta["is_income"] = bool(is_income)
            update_kwargs: Dict[str, Any] = {"ids": [cid], "metadatas": [meta]}
            if new_document is not None:
                update_kwargs["documents"] = [new_document]
                try:
                    new_emb = self.embedding_provider.embed_text(new_document)
                    update_kwargs["embeddings"] = [new_emb]
                except Exception:
                    raw_embs = existing.get("embeddings")
                    if raw_embs is not None and len(raw_embs) > 0:
                        update_kwargs["embeddings"] = raw_embs
            self.tx_collection.update(**update_kwargs)
        except Exception as exc:
            logger.debug("Non-fatal tx chunk metadata update failed for %s: %s", cid, exc)

    def delete_transaction_chunk(self, user_id: str, transaction_id: str) -> None:
        if self.tx_collection.count() == 0:
            return
        cid = f"{user_id}:tx:{transaction_id}"
        try:
            self.tx_collection.delete(ids=[cid], where={"user_id": user_id})
        except Exception as exc:
            logger.debug("Non-fatal tx chunk delete failed for %s: %s", cid, exc)

    def query_transactions(
        self,
        user_id: str,
        query_text: str,
        top_k: int = 25,
        category: Optional[str] = None,
        categories: Optional[List[str]] = None,
        period: Optional[str] = None,
        periods: Optional[List[str]] = None,
        max_distance: Optional[float] = 0.55,
        query_embedding: Optional[List[float]] = None,
    ) -> List[Tuple[str, float]]:
        """
        Semantic search over transaction-level chunks strictly scoped to `user_id`.
        Returns `(transaction_id, cosine_distance)` pairs for subsequent SQL re-aggregation.
        """
        tx_count = self.tx_collection.count()
        if tx_count == 0:
            return []

        if query_embedding is None:
            query_embedding = self.embedding_provider.embed_text(query_text)

        conditions: List[Dict[str, Any]] = [{"user_id": user_id}]

        target_cats: List[str] = []
        if categories:
            for c in categories:
                if c and c not in target_cats:
                    target_cats.append(c)
        if category and category not in target_cats:
            target_cats.append(category)

        if len(target_cats) == 1:
            conditions.append({"category": target_cats[0]})
        elif len(target_cats) > 1:
            conditions.append({"category": {"$in": target_cats}})

        target_periods: List[str] = []
        if periods:
            for p in periods:
                if p and p not in target_periods:
                    target_periods.append(p)
        if period and period not in target_periods:
            target_periods.append(period)

        if len(target_periods) == 1:
            conditions.append({"period": target_periods[0]})
        elif len(target_periods) > 1:
            conditions.append({"period": {"$in": target_periods}})

        where_filter: Dict[str, Any] = (
            {"$and": conditions} if len(conditions) > 1 else {"user_id": user_id}
        )

        try:
            matched_meta = self.tx_collection.get(where=where_filter, include=[])
            matched_count = len((matched_meta or {}).get("ids") or [])
        except Exception:
            matched_count = tx_count

        effective_top_k = min(top_k, matched_count)
        if effective_top_k <= 0:
            return []

        try:
            res = self.tx_collection.query(
                query_embeddings=[query_embedding],
                n_results=effective_top_k,
                where=where_filter,
                include=["metadatas", "distances"],
            )
        except Exception as exc:
            if _is_dimension_error(exc):
                logger.warning(
                    "ChromaDB embedding dimension mismatch during tx query (%s). Resetting collections.",
                    exc,
                )
                self.reset_collection()
                raise VectorDimensionMismatchError(str(exc)) from exc
            if _is_hnsw_internal_error(exc):
                logger.warning(
                    "ChromaDB HNSW InternalError during tx query on '%s' (%s); "
                    "falling back to deterministic cosine scan.",
                    self.tx_collection_name,
                    exc,
                )
                res = self._fallback_cosine_query(
                    self.tx_collection, query_embedding, where_filter, effective_top_k
                )
            else:
                raise

        if not res or not res.get("ids") or not res["ids"][0]:
            return []

        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        matches: List[Tuple[str, float]] = []
        for meta, dist in zip(metas, dists):
            d_val = float(dist)
            if max_distance is not None and d_val > max_distance:
                continue
            tx_id = str(meta.get("transaction_id") or "")
            if tx_id:
                matches.append((tx_id, d_val))
        return matches
