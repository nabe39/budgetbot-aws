"""
High-Level Facade Engine for Personal Finance RAG (BudgetBot).
Implements ADR 0004, ADR 0008, ADR 0010, ADR 0012, ADR 0014, and ADR 0015.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import inspect
import logging
import math
import os
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from pfm_rag.adapters.db import DatabaseAdapter, SQLiteDatabaseAdapter
from pfm_rag.adapters.providers import (
    EmbeddingProvider,
    LangChainLLMProvider,
    LLMProvider,
    MockEmbeddingProvider,
    MockLLMProvider,
    OpenAIEmbeddingProvider,
    OpenAILLMProvider,
    ProviderError,
    SentenceTransformerEmbeddingProvider,
)
from pfm_rag.adapters.vector import (
    ChromaVectorAdapter,
    VectorDimensionMismatchError,
    VectorStoreAdapter,
)
from pfm_rag.aggregator import AggregationEngine, format_currency_vn
from pfm_rag.anomaly import AnomalyDetector
from pfm_rag.normalizer import (
    SEMANTIC_CONCEPTS,
    VietnameseNormalizer,
    _parse_vn_amount,
    _shift_months,
    get_month_range,
    strip_vietnamese_diacritics,
)
from pfm_rag.query_planner import LLMQueryPlanner
from pfm_rag.rewriter import MultiTurnQueryRewriter
from pfm_rag.time_utils import now_local_naive
from pfm_rag.schema import (
    AggregatedChunk,
    AnomalyReport,
    BudgetResponse,
    NormalizedQuery,
    Transaction,
)
from pfm_rag.verification import FaithfulnessVerifier

logger = logging.getLogger(__name__)


def _parse_period_key(period: str) -> Tuple[int, int]:
    parts = period.split("-")
    if len(parts) != 2:
        raise ValueError(f"Invalid period '{period}'. Expected 'YYYY-MM'.")
    year, month = int(parts[0]), int(parts[1])
    if not (1 <= month <= 12):
        raise ValueError(f"Invalid month in period '{period}'. Expected 01..12.")
    return year, month


def _category_chunk_id(user_id: str, period: str, category: str) -> str:
    return f"{user_id}:{period}:{category.replace(' ', '_').lower()}"


def _is_monthly_period_key(period_key: str) -> bool:
    return len(period_key) == 7 and period_key[4] == "-" and period_key[:4].isdigit() and period_key[5:].isdigit()


def _months_in_range(start_date: datetime, end_date: datetime) -> List[str]:
    """Lists YYYY-MM keys spanned by [start_date, end_date], capped at 24 months."""
    y, m = start_date.year, start_date.month
    end_y, end_m = end_date.year, end_date.month
    keys: List[str] = []
    while (y, m) <= (end_y, end_m) and len(keys) < 24:
        keys.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m = 1
            y += 1
    return keys


def _merchant_label(tx: Transaction) -> str:
    raw = (tx.description or tx.category or "Khác").strip()
    return raw[:60] if len(raw) > 60 else raw


def _merchant_group_key(tx: Transaction) -> str:
    norm = strip_vietnamese_diacritics(tx.description or tx.category or "khac")
    # Strip trailing dates/numbers so "Grab di lam 10/05" & "Grab di lam 12/05" group together
    norm = re.sub(r"\b\d{1,2}[\/\-]\d{1,2}(?:[\/\-]\d{2,4})?\b", " ", norm)
    norm = re.sub(r"\b(?:ngay|thang)\s*\d+\b", " ", norm)
    norm = re.sub(r"\s+", " ", norm).strip()
    return norm or strip_vietnamese_diacritics(tx.category)


def _is_english_query(text: str) -> bool:
    q = text.lower()
    vi_markers = (
        "tôi", "tháng", "tuần", "quý", "năm", "bao nhiêu", "chi tiêu", "thu nhập",
        "ăn uống", "di chuyển", "mua sắm", "cuối tuần", "ngày thường", "tại sao",
        "mục tiêu", "nếu cắt", "liệt kê", "còn ", "thì sao",
    )
    if any(m in q for m in vi_markers):
        return False
    en_markers = (
        "how much", "what ", "which ", "compare", "weekend", "weekday", "top ",
        "spend", "spent", "budget", "goal", "list ", "show ", "transaction",
        "category", "all ", "in january", "in february", "in march", "in april",
        "in may", "in june", "in july", "in august", "in september",
        "in october", "in november", "in december",
    )
    return any(m in q for m in en_markers)


def _extract_adhoc_goal_amount(text: str) -> Optional[float]:
    """Extracts an ad-hoc target amount from goal questions like 'mục tiêu Mua Laptop 20 triệu'."""
    q = text.lower()
    m = re.search(
        r"(\d+(?:[.,]\d{3})*(?:[.,]\d+)?)\s*(k|nghìn|nghin|tr|triệu|trieu|tỷ|ty|vnđ|vnd|đồng|m)\b",
        q,
    )
    if not m:
        return None
    val = _parse_vn_amount(m.group(1), m.group(2))
    if val is not None and val >= 100_000:
        return val
    return None


class BudgetRAGEngine:
    """
    Unified entrypoint for personal expense RAG, anomaly detection, and verification.
    """

    def __init__(
        self,
        db_adapter: Optional[DatabaseAdapter] = None,
        vector_adapter: Optional[VectorStoreAdapter] = None,
        llm_provider: Optional[LLMProvider] = None,
        embedding_provider: Optional[EmbeddingProvider] = None,
        normalizer: Optional[VietnameseNormalizer] = None,
        anomaly_detector: Optional[AnomalyDetector] = None,
        reference_time: Optional[datetime] = None,
        allow_mock_fallback: Optional[bool] = None,
        fallback_on_llm_error: Optional[bool] = None,
        budget_caps_provider: Optional[Callable[[str], Dict[str, float]]] = None,
        advisor_context_provider: Optional[Callable[[str, Optional[str]], Dict[str, Any]]] = None,
    ):
        self.normalizer = normalizer or VietnameseNormalizer(reference_time=reference_time)
        self.anomaly_detector = anomaly_detector or AnomalyDetector()
        self.db = db_adapter or SQLiteDatabaseAdapter()
        self.budget_caps_provider = budget_caps_provider
        self.advisor_context_provider = advisor_context_provider

        if fallback_on_llm_error is None:
            raw_fb = (
                os.getenv("PFM_RAG_LLM_ERROR_FALLBACK")
                or os.getenv("RAG_LLM_ERROR_FALLBACK")
                or ""
            ).strip().lower()
            fallback_on_llm_error = raw_fb in ("1", "true", "yes")
        self.fallback_on_llm_error: bool = bool(fallback_on_llm_error)

        if allow_mock_fallback is None:
            allow_mock_fallback = os.getenv("PFM_RAG_ALLOW_MOCK", "true").strip().lower() not in (
                "0",
                "false",
                "no",
            )

        has_openai = bool(os.getenv("OPENAI_API_KEY"))
        llm_base_url = (os.getenv("PFM_RAG_LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL") or "").strip()
        llm_provider_env = (os.getenv("PFM_RAG_LLM_PROVIDER") or "").strip().lower()
        has_gemini = bool((os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip())
        has_ollama = llm_provider_env == "ollama" or bool((os.getenv("OLLAMA_BASE_URL") or "").strip())
        has_llm_backend = bool(
            has_openai
            or (os.getenv("PFM_RAG_LLM_API_KEY") or "").strip()
            or llm_base_url
            or has_gemini
            or has_ollama
        )
        emb_backend = os.getenv("PFM_RAG_EMBEDDING_PROVIDER", "").strip().lower()
        emb_base_url = (os.getenv("PFM_RAG_EMBEDDING_BASE_URL") or "").strip()
        emb_api_key = (os.getenv("PFM_RAG_EMBEDDING_API_KEY") or "").strip()
        emb_device = (os.getenv("PFM_RAG_EMBEDDING_DEVICE") or "").strip() or None

        if embedding_provider:
            self.embedding_provider = embedding_provider
        elif emb_backend == "local":
            local_model = (
                (os.getenv("PFM_RAG_EMBEDDING_MODEL") or "").strip()
                or SentenceTransformerEmbeddingProvider.DEFAULT_MODEL
            )
            self.embedding_provider = SentenceTransformerEmbeddingProvider(
                model_name=local_model,
                device=emb_device,
            )
        elif emb_base_url or has_openai or emb_api_key:
            self.embedding_provider = OpenAIEmbeddingProvider()
        elif allow_mock_fallback:
            logger.warning(
                "No embedding backend configured; falling back to MockEmbeddingProvider. "
                "Set PFM_RAG_EMBEDDING_BASE_URL, OPENAI_API_KEY, PFM_RAG_EMBEDDING_PROVIDER=local, "
                "or pass an EmbeddingProvider for production use."
            )
            self.embedding_provider = MockEmbeddingProvider()
        else:
            raise ValueError(
                "OPENAI_API_KEY, PFM_RAG_EMBEDDING_BASE_URL, or PFM_RAG_EMBEDDING_PROVIDER=local "
                "is required when allow_mock_fallback=False and no embedding_provider is supplied."
            )

        if llm_provider:
            self.llm = llm_provider
        elif has_llm_backend:
            if llm_provider_env == "openai_raw":
                self.llm = OpenAILLMProvider()
            else:
                self.llm = LangChainLLMProvider.from_env()
        elif allow_mock_fallback:
            logger.warning(
                "No LLM backend configured; falling back to MockLLMProvider. "
                "Set PFM_RAG_LLM_BASE_URL, OPENAI_API_KEY, GEMINI_API_KEY, or pass an LLMProvider for production use."
            )
            self.llm = MockLLMProvider()
        else:
            raise ValueError(
                "OPENAI_API_KEY, GEMINI_API_KEY, PFM_RAG_LLM_BASE_URL, or PFM_RAG_LLM_PROVIDER "
                "is required when allow_mock_fallback=False and no llm_provider is supplied."
            )

        if vector_adapter:
            self.vector_store = vector_adapter
        else:
            self.vector_store = ChromaVectorAdapter(embedding_provider=self.embedding_provider)

    @property
    def reference_time(self) -> datetime:
        return self.normalizer.reference_time

    @property
    def is_using_mock_llm(self) -> bool:
        return isinstance(self.llm, MockLLMProvider)

    @property
    def is_using_mock_embeddings(self) -> bool:
        return isinstance(self.embedding_provider, MockEmbeddingProvider)

    def _reindex_period(
        self,
        user_id: str,
        period: str,
        touched_categories: Optional[Set[str]] = None,
    ) -> None:
        """
        ADR 0004 & ADR 0015 targeted incremental re-indexing:
        Recomputes and re-embeds ONLY the Monthly Overview chunk and the specific
        affected Monthly Category chunks from the authoritative relational store,
        deleting any category/overview chunk whose transactions became empty.
        """
        year, month = _parse_period_key(period)
        month_start, month_end = get_month_range(year, month)
        month_txs = self.db.get_transactions(user_id, start_date=month_start, end_date=month_end)

        if not month_txs:
            if hasattr(self.vector_store, "delete_period_chunks"):
                self.vector_store.delete_period_chunks(user_id, period)
            else:
                self.vector_store.delete_chunk(user_id, f"{user_id}:{period}:overview")
                if touched_categories:
                    for cat in touched_categories:
                        self.vector_store.delete_chunk(user_id, _category_chunk_id(user_id, period, cat))
            return

        if touched_categories is None:
            # Full month aggregation: purge stale/orphan category chunks for this period first
            if hasattr(self.vector_store, "delete_period_chunks"):
                self.vector_store.delete_period_chunks(user_id, period)
            month_chunks = AggregationEngine.aggregate_month(user_id, period, month_txs)
            self.vector_store.upsert_chunks(user_id, month_chunks)
            tx_chunks = AggregationEngine.generate_transaction_chunks(user_id, month_txs)
            if tx_chunks:
                self.vector_store.upsert_transaction_chunks(user_id, tx_chunks)
            return

        # Targeted update: Overview chunk + ONLY touched expense categories
        chunks_to_upsert: List[AggregatedChunk] = [
            AggregationEngine.generate_overview_chunk(user_id, period, month_txs)
        ]
        expense_by_cat: Dict[str, List[Transaction]] = defaultdict(list)
        for tx in month_txs:
            if not tx.is_income:
                expense_by_cat[tx.category].append(tx)

        for cat in touched_categories:
            cat_txs = expense_by_cat.get(cat, [])
            if cat_txs:
                chunks_to_upsert.append(
                    AggregationEngine.generate_category_chunk(user_id, period, cat, cat_txs)
                )
            else:
                self.vector_store.delete_chunk(user_id, _category_chunk_id(user_id, period, cat))

        self.vector_store.upsert_chunks(user_id, chunks_to_upsert)

    def reindex_period(
        self,
        user_id: str,
        period: str,
        touched_categories: Optional[Set[str]] = None,
    ) -> None:
        """
        Public wrapper triggering incremental re-indexing for a specific YYYY-MM period
        from the authoritative relational database store.
        """
        self._reindex_period(user_id, period, touched_categories=touched_categories)

    def reindex_user(self, user_id: str) -> int:
        """
        Rebuilds all monthly overview, category, and transaction vector chunks for a user
        directly from the relational database store, cleaning up any stale/orphan chunks.
        """
        txs = self.db.get_transactions(user_id)
        if not txs:
            if hasattr(self.vector_store, "delete_user_chunks"):
                self.vector_store.delete_user_chunks(user_id)
            return 0
        chunks = AggregationEngine.aggregate_all(user_id, txs)
        if not chunks:
            if hasattr(self.vector_store, "delete_user_chunks"):
                self.vector_store.delete_user_chunks(user_id)
            return 0
        self.vector_store.upsert_chunks(user_id, chunks)
        tx_chunks = AggregationEngine.generate_transaction_chunks(user_id, txs)
        if tx_chunks:
            self.vector_store.upsert_transaction_chunks(user_id, tx_chunks)
        if hasattr(self.vector_store, "delete_stale_chunks"):
            self.vector_store.delete_stale_chunks(
                user_id,
                [c.id for c in chunks],
                [c.id for c in tx_chunks],
            )
        return len(chunks)

    def sync_transactions(self, user_id: str, transactions: List[Transaction]) -> int:
        """
        Saves transactions to the relational store and incrementally re-indexes ONLY
        the affected monthly overview and category chunks from full persisted state.
        """
        if not transactions:
            return 0

        for tx in transactions:
            if tx.user_id != user_id:
                raise ValueError(
                    f"Transaction '{tx.id}' has user_id='{tx.user_id}', expected '{user_id}'."
                )

        touched_by_period: Dict[str, Set[str]] = defaultdict(set)

        for tx in transactions:
            new_period = tx.date.strftime("%Y-%m")
            if not tx.is_income:
                touched_by_period[new_period].add(tx.category)
            else:
                # Ensure overview chunk is still updated for income-only mutations
                touched_by_period.setdefault(new_period, set())

            existing = self.db.get_transaction(user_id, tx.id)
            if existing is not None:
                old_period = existing.date.strftime("%Y-%m")
                touched_by_period.setdefault(old_period, set())
                if not existing.is_income and (
                    old_period != new_period
                    or existing.category != tx.category
                    or tx.is_income
                ):
                    touched_by_period[old_period].add(existing.category)

        # 1. Persist to relational DB
        self.db.save_transactions(transactions)

        # 2. Incrementally re-index only affected periods & categories
        for period in sorted(touched_by_period.keys()):
            self._reindex_period(
                user_id,
                period,
                touched_categories=touched_by_period[period],
            )

        # 3. Upsert transaction/merchant-level semantic chunks for fuzzy retrieval
        tx_chunks = AggregationEngine.generate_transaction_chunks(user_id, transactions)
        if tx_chunks:
            self.vector_store.upsert_transaction_chunks(user_id, tx_chunks)

        return len(transactions)

    def handle_category_correction(
        self,
        user_id: str,
        transaction_id: str,
        new_category: str,
        old_category: Optional[str] = None,
    ) -> bool:
        """
        ADR 0015 Event hook for Smart Input feedback loop: updates category and triggers
        targeted incremental re-indexing of ONLY the old category, new category, and overview chunks.
        Returns True if updated, False if the transaction was not found.
        """
        target = self.db.get_transaction(user_id, transaction_id)
        if not target:
            return False

        actual_old_cat = target.category
        if actual_old_cat == new_category and (old_category is None or old_category == new_category):
            return True

        was_income = target.is_income
        target.category = new_category
        target.is_income = new_category.strip().lower() in (
            "income",
            "thu nhập",
            "thu nhap",
            "lương",
            "luong",
            "salary",
            "thưởng",
            "thuong",
        )
        self.db.save_transactions([target])

        period = target.date.strftime("%Y-%m")
        touched: Set[str] = set()
        if not was_income:
            touched.add(actual_old_cat)
            if old_category:
                touched.add(old_category)
        if not target.is_income:
            touched.add(new_category)

        self._reindex_period(user_id, period, touched_categories=touched)
        try:
            updated_chunk = AggregationEngine.generate_transaction_chunk(user_id, target)
            self.vector_store.update_transaction_chunk_category(
                user_id,
                transaction_id,
                new_category,
                new_document=updated_chunk.text_content,
                is_income=target.is_income,
            )
        except TypeError:
            try:
                updated_chunk = AggregationEngine.generate_transaction_chunk(user_id, target)
                self.vector_store.update_transaction_chunk_category(
                    user_id,
                    transaction_id,
                    new_category,
                    new_document=updated_chunk.text_content,
                )
            except TypeError:
                self.vector_store.update_transaction_chunk_category(user_id, transaction_id, new_category)
        except Exception as exc:
            logger.warning("Failed to update transaction chunk for %s: %s", transaction_id, exc)
            self.vector_store.update_transaction_chunk_category(user_id, transaction_id, new_category)
        return True

    def delete_transaction(self, user_id: str, transaction_id: str) -> bool:
        """
        Deletes a transaction from the relational store and updates/cleans up affected vector chunks.
        Returns True if deleted, False if not found.
        """
        target = self.db.get_transaction(user_id, transaction_id)
        if not target:
            return False

        deleted = self.db.delete_transaction(user_id, transaction_id)
        if not deleted:
            return False

        period = target.date.strftime("%Y-%m")
        touched = {target.category} if not target.is_income else set()
        self._reindex_period(user_id, period, touched_categories=touched)
        self.vector_store.delete_transaction_chunk(user_id, transaction_id)
        return True

    def detect_anomalies(self, user_id: str, period: Optional[str] = None) -> List[AnomalyReport]:
        """
        Identifies unusual spending using statistical category baselines.
        """
        if period:
            year, month = _parse_period_key(period)
            start_date, end_date = get_month_range(year, month)
            txs = self.db.get_transactions(user_id, start_date=start_date, end_date=end_date)
        else:
            txs = self.db.get_transactions(user_id)
        return self.anomaly_detector.detect_anomalies(txs)

    @staticmethod
    def _partition_categories_detailed(
        target_categories: List[str],
    ) -> Tuple[Optional[List[str]], bool, bool]:
        """
        Splits normalized target categories into (expense_cats, is_income_only, include_income).
        Preserves Income when combined with expense categories (e.g. 'lương và ăn uống').
        """
        if not target_categories:
            return None, False, False
        income_tokens = ("income", "thu nhập", "lương")
        has_income = any(c.strip().lower() in income_tokens for c in target_categories)
        expense_cats = [
            c for c in target_categories if c.strip().lower() not in income_tokens
        ]
        if expense_cats:
            return expense_cats, False, has_income
        return None, True, True

    @staticmethod
    def _partition_categories(
        target_categories: List[str],
    ) -> Tuple[Optional[List[str]], bool]:
        """Splits normalized target categories into expense filters vs income-only intent."""
        expense_cats, is_income_only, _ = BudgetRAGEngine._partition_categories_detailed(target_categories)
        return expense_cats, is_income_only

    def _safe_embed_query(self, query_text: str) -> Tuple[Optional[List[float]], bool]:
        """Pre-embeds a query once for multi-scope lookups; skips if store is empty or embedding fails."""
        collection = getattr(self.vector_store, "collection", None)
        if collection is not None and hasattr(collection, "count"):
            try:
                if collection.count() == 0:
                    return None, True
            except Exception:
                pass
        try:
            return self.embedding_provider.embed_text(query_text), False
        except ProviderError as exc:
            logger.warning(
                "Non-fatal query embedding failure (continuing with SQL-verified metrics): %s",
                exc,
            )
            return None, True

    def _safe_vector_query(
        self,
        user_id: str,
        query_text: str,
        *,
        top_k: int = 4,
        category: Optional[str] = None,
        period: Optional[str] = None,
        categories: Optional[List[str]] = None,
        query_embedding: Optional[List[float]] = None,
    ) -> List[AggregatedChunk]:
        """Queries ChromaDB while letting SQL-verified paths succeed if remote embeddings fail."""
        kwargs: Dict[str, Any] = {
            "top_k": top_k,
            "category": category,
            "period": period,
            "categories": categories,
        }
        try:
            sig = inspect.signature(self.vector_store.query)
            if query_embedding is not None and "query_embedding" in sig.parameters:
                kwargs["query_embedding"] = query_embedding
        except (TypeError, ValueError):
            pass

        try:
            return self.vector_store.query(user_id, query_text, **kwargs)
        except VectorDimensionMismatchError:
            raise
        except ProviderError as exc:
            logger.warning(
                "Non-fatal vector retrieval failure (continuing with SQL-verified metrics): %s",
                exc,
            )
            return []

    def _expand_keywords(self, norm_query: NormalizedQuery) -> List[str]:
        """Combines explicit merchant/entity keywords with semantic concept expansion terms."""
        terms: List[str] = []
        for kw in norm_query.search_keywords:
            if kw and kw not in terms:
                terms.append(kw)
        for concept in norm_query.semantic_concepts:
            cfg = SEMANTIC_CONCEPTS.get(concept) or {}
            for exp in cfg.get("expansions", []):
                if exp and exp not in terms:
                    terms.append(exp)
        return terms

    def _safe_tx_vector_query(
        self,
        user_id: str,
        query_text: str,
        *,
        top_k: int = 80,
        categories: Optional[List[str]] = None,
        periods: Optional[List[str]] = None,
        max_distance: float = 0.48,
        query_embedding: Optional[List[float]] = None,
    ) -> List[str]:
        """
        Path B (Transaction-level Vector Search): finds fuzzy semantic candidate IDs
        from ChromaDB `tx_collection` ONLY when real embeddings are active.
        """
        if self.is_using_mock_embeddings:
            return []
        try:
            matches = self.vector_store.query_transactions(
                user_id,
                query_text,
                top_k=top_k,
                categories=categories,
                periods=periods,
                max_distance=max_distance,
                query_embedding=query_embedding,
            )
            return [tx_id for tx_id, _dist in matches if tx_id]
        except VectorDimensionMismatchError:
            raise
        except ProviderError as exc:
            logger.warning("Non-fatal tx vector query failure (using SQL keyword filter): %s", exc)
            return []
        except Exception as exc:
            logger.debug("Non-fatal tx vector query error: %s", exc)
            return []

    def _resolve_hybrid_scope(
        self,
        user_id: str,
        scope: Any,
        norm_query: NormalizedQuery,
        target_cats: Optional[List[str]],
        query_embedding: Optional[List[float]] = None,
    ) -> Tuple[Dict[str, Any], List[Transaction], Dict[str, Dict[str, Any]]]:
        """
        Executes Dual-Level Hybrid Retrieval (Path A SQL filter + Path B Transaction Vector Search)
        and deterministic SQL re-aggregation for a single TemporalScope.
        """
        day_filter = norm_query.day_type if norm_query.day_type in ("weekend", "weekday") else None
        effective_query_text = norm_query.rewritten_query or norm_query.original_query

        # When filtering by semantic concept (e.g., coffee_tea), search across ALL categories so
        # 'Cafe Highland' under Entertainment/Giải trí AND 'Highlands' under Food both match,
        # UNLESS the user explicitly constrained a category ("danh mục ...", "nhóm ...", "category ...").
        kw_cat_filter: Optional[List[str]] = target_cats
        _has_explicit_cat_constraint = bool(
            re.search(r"\b(?:danh\s*m[uụ]c|nh[oó]m|category|categories)\b", effective_query_text, re.I)
        )
        if norm_query.use_keyword_filter and norm_query.semantic_concepts and not _has_explicit_cat_constraint:
            kw_cat_filter = None

        matched_ids: Optional[List[str]] = None
        expanded_keywords = self._expand_keywords(norm_query) if norm_query.use_keyword_filter else []

        if norm_query.use_keyword_filter and expanded_keywords:
            # Path A: Exact/diacritic-insensitive SQL keyword & concept match
            sql_matches = self.db.get_transactions(
                user_id,
                start_date=scope.start_date,
                end_date=scope.end_date,
                categories=kw_cat_filter,
                keywords=expanded_keywords,
                excluded_categories=norm_query.excluded_categories or None,
                excluded_keywords=norm_query.excluded_keywords or None,
                min_amount=norm_query.min_amount,
                max_amount=norm_query.max_amount,
                day_type=day_filter,
                weekdays=norm_query.weekdays,
            )
            union_ids: Set[str] = {t.id for t in sql_matches}

            # Path B: Fuzzy semantic vector search ONLY for conceptual/fuzzy queries
            # Exact merchant/brand keyword queries (e.g. "Tiki", "Lazada") must NOT union
            # unrelated same-category vector neighbors (e.g. "Vincom Center").
            if norm_query.semantic_concepts:
                vec_periods = _months_in_range(scope.start_date, scope.end_date)
                vec_ids = self._safe_tx_vector_query(
                    user_id,
                    effective_query_text,
                    top_k=80,
                    categories=kw_cat_filter,
                    periods=vec_periods if len(vec_periods) <= 12 else None,
                    query_embedding=query_embedding,
                )
                union_ids.update(vec_ids)
            matched_ids = sorted(union_ids)

            # Re-aggregate strictly via SQL / DatabaseAdapter using the verified candidate IDs
            metrics = self.db.compute_period_metrics(
                user_id,
                scope.start_date,
                scope.end_date,
                categories=kw_cat_filter,
                excluded_categories=norm_query.excluded_categories or None,
                excluded_keywords=norm_query.excluded_keywords or None,
                transaction_ids=matched_ids,
                min_amount=norm_query.min_amount,
                max_amount=norm_query.max_amount,
                day_type=day_filter,
                weekdays=norm_query.weekdays,
            )
            period_txs = self.db.get_transactions(
                user_id,
                start_date=scope.start_date,
                end_date=scope.end_date,
                categories=kw_cat_filter,
                excluded_categories=norm_query.excluded_categories or None,
                excluded_keywords=norm_query.excluded_keywords or None,
                transaction_ids=matched_ids,
                min_amount=norm_query.min_amount,
                max_amount=norm_query.max_amount,
                day_type=day_filter,
                weekdays=norm_query.weekdays,
                order_by=norm_query.sort_by or ("amount_desc" if norm_query.top_n else "date_desc"),
            )
        else:
            metrics = self.db.compute_period_metrics(
                user_id,
                scope.start_date,
                scope.end_date,
                categories=target_cats,
                excluded_categories=norm_query.excluded_categories or None,
                excluded_keywords=norm_query.excluded_keywords or None,
                min_amount=norm_query.min_amount,
                max_amount=norm_query.max_amount,
                day_type=day_filter,
                weekdays=norm_query.weekdays,
            )
            period_txs = self.db.get_transactions(
                user_id,
                start_date=scope.start_date,
                end_date=scope.end_date,
                categories=target_cats,
                excluded_categories=norm_query.excluded_categories or None,
                excluded_keywords=norm_query.excluded_keywords or None,
                min_amount=norm_query.min_amount,
                max_amount=norm_query.max_amount,
                day_type=day_filter,
                weekdays=norm_query.weekdays,
                order_by=norm_query.sort_by or ("amount_desc" if norm_query.top_n else "date_desc"),
            )

        # Deterministic merchant/description breakdown for expenses
        merchant_groups: Dict[str, Dict[str, Any]] = {}
        for tx in period_txs:
            if tx.is_income:
                continue
            gkey = _merchant_group_key(tx)
            entry = merchant_groups.get(gkey)
            if entry is None:
                merchant_groups[gkey] = {
                    "label": _merchant_label(tx),
                    "total": round(tx.amount, 2),
                    "count": 1,
                    "category": tx.category,
                }
            else:
                entry["total"] = round(entry["total"] + tx.amount, 2)
                entry["count"] += 1

        sorted_merchants = dict(
            sorted(merchant_groups.items(), key=lambda kv: kv[1]["total"], reverse=True)[:10]
        )
        return metrics, period_txs, sorted_merchants

    @staticmethod
    def _compute_root_cause_drivers(
        txs_curr: List[Transaction],
        txs_prev: List[Transaction],
    ) -> List[Dict[str, Any]]:
        """Computes merchant/description-level deltas explaining WHY period A changed vs period B."""
        curr_map: Dict[str, Dict[str, Any]] = {}
        for t in txs_curr:
            if t.is_income:
                continue
            k = _merchant_group_key(t)
            if k not in curr_map:
                curr_map[k] = {"label": _merchant_label(t), "category": t.category, "curr": 0.0, "curr_count": 0}
            curr_map[k]["curr"] = round(curr_map[k]["curr"] + t.amount, 2)
            curr_map[k]["curr_count"] += 1

        prev_map: Dict[str, Dict[str, Any]] = {}
        for t in txs_prev:
            if t.is_income:
                continue
            k = _merchant_group_key(t)
            if k not in prev_map:
                prev_map[k] = {"label": _merchant_label(t), "category": t.category, "prev": 0.0, "prev_count": 0}
            prev_map[k]["prev"] = round(prev_map[k]["prev"] + t.amount, 2)
            prev_map[k]["prev_count"] += 1

        drivers: List[Dict[str, Any]] = []
        all_keys = set(curr_map.keys()) | set(prev_map.keys())
        for k in all_keys:
            c_info = curr_map.get(k)
            p_info = prev_map.get(k)
            curr_amt = c_info["curr"] if c_info else 0.0
            prev_amt = p_info["prev"] if p_info else 0.0
            delta = round(curr_amt - prev_amt, 2)
            if abs(delta) <= 0.0:
                continue
            drivers.append(
                {
                    "merchant": (c_info or p_info)["label"],  # type: ignore[index]
                    "category": (c_info or p_info)["category"],  # type: ignore[index]
                    "current_amount": curr_amt,
                    "previous_amount": prev_amt,
                    "delta": delta,
                    "current_count": c_info["curr_count"] if c_info else 0,
                    "previous_count": p_info["prev_count"] if p_info else 0,
                }
            )
        drivers.sort(key=lambda d: abs(d["delta"]), reverse=True)
        return drivers[:5]

    def _enrich_with_advisor_context(
        self,
        user_id: str,
        norm_query: NormalizedQuery,
        primary_scope: Any,
        metrics: Dict[str, Any],
        period_txs: List[Transaction],
        context_lines: List[str],
        history: Optional[List[Dict[str, str]]] = None,
    ) -> None:
        """
        Path C (Advisor Context Adapter): reads deterministic forecast, recurring leaks,
        and saved savings goals from advisor.py / goals.py and runs exact What-if math.
        """
        if norm_query.advisor_intent is None:
            return

        advisor_data: Dict[str, Any] = {}
        if self.advisor_context_provider is not None:
            target_month = (
                primary_scope.period_key
                if _is_monthly_period_key(primary_scope.period_key)
                else None
            )
            try:
                advisor_data = self.advisor_context_provider(user_id, target_month) or {}
            except Exception as exc:
                logger.warning("Failed to fetch advisor context for user '%s': %s", user_id, exc)
                advisor_data = {}

        forecast = advisor_data.get("forecast") or {}
        goals = advisor_data.get("goals") or []
        leaks = forecast.get("recurring_leaks") or []
        baseline = forecast.get("baseline") or {}

        # Derive monthly surplus from advisor forecast/baseline, falling back to UNSCOPED period SQL metrics
        # so keyword-filtered What-If queries (e.g. "cắt 50% tiền Grab") never use filtered net_savings = -grab_spend.
        baseline_surplus = float(baseline.get("avg_net") or 0.0)
        projected_net = float(forecast.get("projected_net") or 0.0)
        fallback_net = metrics.get("net_savings")
        if metrics.get("is_scoped_query"):
            try:
                unscoped_m = self.db.compute_period_metrics(
                    user_id,
                    primary_scope.start_date,
                    primary_scope.end_date,
                )
                fallback_net = unscoped_m.get("net_savings")
            except Exception:
                pass
        if fallback_net is None and metrics.get("periods_summary"):
            fallback_net = metrics["periods_summary"][0].get("net_savings")
        current_surplus = (
            baseline_surplus
            if baseline_surplus != 0.0
            else (projected_net if projected_net != 0.0 else float(fallback_net or 0.0))
        )

        context_lines.append("\n### MỤC TIÊU, DỰ BÁO & RÒ RỈ CHI TIÊU (ADVISOR & GOALS CONTEXT):")

        if forecast:
            advisor_forecast_summary = {
                "month": forecast.get("month"),
                "daily_burn_rate": float(forecast.get("daily_burn_rate") or 0.0),
                "current_expense": float(forecast.get("current_expense") or 0.0),
                "projected_expense": float(forecast.get("projected_expense") or 0.0),
                "projected_net": projected_net,
                "baseline_avg_net": baseline_surplus,
                "days_elapsed": int(forecast.get("days_elapsed") or 0),
                "days_remaining": int(forecast.get("days_remaining") or 0),
            }
            metrics["advisor_forecast"] = advisor_forecast_summary
            context_lines.append(
                f"- Dự báo tháng {forecast.get('month', primary_scope.period_key)}: "
                f"Tốc độ chi {format_currency_vn(advisor_forecast_summary['daily_burn_rate'])}/ngày | "
                f"Dự kiến tổng chi cuối tháng {format_currency_vn(advisor_forecast_summary['projected_expense'])} | "
                f"Dự kiến số dư cuối tháng {format_currency_vn(projected_net)} | "
                f"Thặng dư TB 3 tháng {format_currency_vn(baseline_surplus)}/tháng"
            )
            at_risk_caps = [
                c
                for c in (forecast.get("cap_forecasts") or [])
                if c.get("status") in ("at_risk", "exceeded", "warning")
            ]
            if at_risk_caps:
                metrics["at_risk_caps"] = at_risk_caps
                for c in at_risk_caps[:4]:
                    context_lines.append(
                        f"  + Hạn mức rủi ro [{c.get('category')}]: Đã chi {format_currency_vn(float(c.get('spent', 0)))} / "
                        f"Hạn mức {format_currency_vn(float(c.get('cap', 0)))} | "
                        f"Dự kiến cuối tháng {format_currency_vn(float(c.get('projected_spend', 0)))} ({c.get('projected_pct', 0)}%)"
                    )

        if leaks:
            top_leaks = leaks[:5]
            metrics["recurring_leaks"] = top_leaks
            total_leak_monthly = round(sum(float(lk.get("total_amount") or 0.0) for lk in leaks), 2)
            metrics["total_recurring_leaks_monthly"] = total_leak_monthly
            context_lines.append(
                f"- Rò rỉ chi tiêu lặp lại phát hiện ({len(leaks)} nhóm, tổng {format_currency_vn(total_leak_monthly)}/tháng):"
            )
            for lk in top_leaks:
                context_lines.append(
                    f"  + {lk.get('pattern')} ({lk.get('category')}): {lk.get('count')} lần, "
                    f"tổng {format_currency_vn(float(lk.get('total_amount', 0)))}/tháng "
                    f"(~{format_currency_vn(float(lk.get('annualized_impact', 0)))}/năm)"
                )

        # Evaluate saved goals + any ad-hoc goal amount mentioned in the user's question
        evaluated_goals: List[Dict[str, Any]] = []
        q_norm = strip_vietnamese_diacritics(norm_query.original_query)
        matched_goal: Optional[Dict[str, Any]] = None

        for g in goals:
            g_target = float(g.get("target_amount") or 0.0)
            g_months = max(1, int(g.get("target_months") or 1))
            g_req = round(g_target / g_months, 2)
            months_at_pace = math.ceil(g_target / current_surplus) if current_surplus > 0 else None
            est_completion: Optional[str] = None
            if months_at_pace is not None and months_at_pace <= 600:
                est_y, est_m = _shift_months(
                    primary_scope.start_date.year, primary_scope.start_date.month, months_at_pace
                )
                est_completion = f"{est_m:02d}/{est_y}"
            feasible = current_surplus >= g_req
            gap = round(max(0.0, g_req - max(0.0, current_surplus)), 2)
            g_entry: Dict[str, Any] = {
                "id": g.get("id"),
                "name": g.get("name"),
                "target_amount": g_target,
                "target_months": g_months,
                "monthly_required": g_req,
                "current_monthly_surplus": round(current_surplus, 2),
                "monthly_gap": gap,
                "feasible_at_current_pace": feasible,
                "months_at_current_pace": months_at_pace,
            }
            if est_completion is not None:
                g_entry["estimated_completion_month"] = est_completion
            if current_surplus <= 0:
                g_entry["break_even_monthly_gap"] = round(abs(current_surplus), 2)
            evaluated_goals.append(g_entry)
            g_name_norm = strip_vietnamese_diacritics(str(g.get("name") or ""))
            if g_name_norm and any(tok in q_norm for tok in g_name_norm.split() if len(tok) >= 3):
                matched_goal = g_entry

        adhoc_amount = _extract_adhoc_goal_amount(norm_query.original_query)
        if adhoc_amount is None and matched_goal is None and history:
            for turn in reversed(history[-6:]):
                if isinstance(turn, dict) and str(turn.get("role", "")).strip().lower() == "user":
                    cand_amt = _extract_adhoc_goal_amount(str(turn.get("content") or ""))
                    if cand_amt is not None:
                        adhoc_amount = cand_amt
                        break
        if adhoc_amount is not None and not any(
            abs(g["target_amount"] - adhoc_amount) <= 1000.0 for g in evaluated_goals
        ):
            months_at_pace = math.ceil(adhoc_amount / current_surplus) if current_surplus > 0 else None
            est_completion = None
            if months_at_pace is not None and months_at_pace <= 600:
                est_y, est_m = _shift_months(
                    primary_scope.start_date.year, primary_scope.start_date.month, months_at_pace
                )
                est_completion = f"{est_m:02d}/{est_y}"
            adhoc_entry: Dict[str, Any] = {
                "name": "Mục tiêu trong câu hỏi",
                "target_amount": adhoc_amount,
                "target_months": months_at_pace or 12,
                "monthly_required": round(adhoc_amount / (months_at_pace or 12), 2),
                "current_monthly_surplus": round(current_surplus, 2),
                "monthly_gap": round(max(0.0, (adhoc_amount / (months_at_pace or 12)) - max(0.0, current_surplus)), 2),
                "feasible_at_current_pace": current_surplus > 0,
                "months_at_current_pace": months_at_pace,
            }
            if est_completion is not None:
                adhoc_entry["estimated_completion_month"] = est_completion
            if current_surplus <= 0:
                adhoc_entry["break_even_monthly_gap"] = round(abs(current_surplus), 2)
            evaluated_goals.insert(0, adhoc_entry)
            matched_goal = adhoc_entry

        if evaluated_goals:
            metrics["goals"] = evaluated_goals
            context_lines.append("- Đánh giá mục tiêu tiết kiệm:")
            for ge in evaluated_goals[:4]:
                if ge["months_at_current_pace"] is not None:
                    est_suffix = (
                        f" (dự kiến đạt vào Tháng {ge['estimated_completion_month']})"
                        if ge.get("estimated_completion_month")
                        else ""
                    )
                    pace_txt = f"cần khoảng {ge['months_at_current_pace']} tháng với thặng dư hiện tại{est_suffix}"
                elif ge.get("break_even_monthly_gap", 0.0) > 0:
                    pace_txt = (
                        f"đang thâm hụt {format_currency_vn(ge['break_even_monthly_gap'])}/tháng, "
                        "chưa có thặng dư dương để tích lũy"
                    )
                else:
                    pace_txt = "chưa có thặng dư dương để tích lũy"
                context_lines.append(
                    f"  + {ge['name']}: Mục tiêu {format_currency_vn(ge['target_amount'])} "
                    f"(cần {format_currency_vn(ge['monthly_required'])}/tháng trong {ge['target_months']} tháng | "
                    f"thặng dư hiện tại {format_currency_vn(ge['current_monthly_surplus'])}/tháng | "
                    f"thiếu {format_currency_vn(ge['monthly_gap'])}/tháng | {pace_txt})"
                )

        # Deterministic What-if Simulator
        if norm_query.advisor_intent == "what_if":
            cut_pct = float(norm_query.what_if_cut_pct or 50.0)
            target_spend = 0.0
            target_label = "các khoản rò rỉ lặp lại"

            if norm_query.use_keyword_filter or norm_query.semantic_concepts:
                # Target spend comes directly from the matched merchant/concept transactions
                target_spend = float(metrics.get("total_expense") or 0.0)
                kws = norm_query.search_keywords or norm_query.semantic_concepts
                target_label = ", ".join(kws)
            elif leaks:
                target_spend = round(sum(float(lk.get("total_amount") or 0.0) for lk in leaks), 2)
            else:
                target_spend = float(metrics.get("total_expense") or 0.0)
                target_label = ", ".join(norm_query.target_categories) or "tổng chi tiêu kỳ này"

            # Normalize to monthly basis for multi-month scopes (> 31 days); single months & shorter keep 1.0
            span_days = max(1, (primary_scope.end_date.date() - primary_scope.start_date.date()).days + 1)
            n_months_span = 1.0 if span_days <= 31 else max(1.0, span_days / 30.4375)
            monthly_target_spend = round(target_spend / n_months_span, 2)
            monthly_savings_gain = round(monthly_target_spend * (cut_pct / 100.0), 2)
            annual_savings_gain = round(monthly_savings_gain * 12.0, 2)
            new_monthly_surplus = round(current_surplus + monthly_savings_gain, 2)

            primary_goal = matched_goal or (evaluated_goals[0] if evaluated_goals else None)
            what_if_metrics: Dict[str, Any] = {
                "cut_pct": cut_pct,
                "target_label": target_label,
                "monthly_target_spend": monthly_target_spend,
                "monthly_savings_gain": monthly_savings_gain,
                "annual_savings_gain": annual_savings_gain,
                "current_monthly_surplus": round(current_surplus, 2),
                "new_monthly_surplus": new_monthly_surplus,
            }

            if primary_goal and primary_goal["target_amount"] > 0:
                g_amt = primary_goal["target_amount"]
                months_before = math.ceil(g_amt / current_surplus) if current_surplus > 0 else None
                months_after = math.ceil(g_amt / new_monthly_surplus) if new_monthly_surplus > 0 else None
                months_saved = (
                    max(0, months_before - months_after)
                    if (months_before is not None and months_after is not None)
                    else None
                )
                what_if_metrics["goal_name"] = primary_goal["name"]
                what_if_metrics["goal_target_amount"] = g_amt
                what_if_metrics["months_before"] = months_before
                what_if_metrics["months_after"] = months_after
                what_if_metrics["months_saved"] = months_saved

            metrics["what_if"] = what_if_metrics
            context_lines.append("\n### MÔ PHỎNG KỊCH BẢN WHAT-IF (DETERMINISTIC SIMULATION):")
            context_lines.append(
                f"- Nếu cắt giảm {cut_pct:.0f}% nhóm [{target_label}] "
                f"(mức chi hiện tại {format_currency_vn(monthly_target_spend)}/tháng): "
                f"dư thêm {format_currency_vn(monthly_savings_gain)}/tháng "
                f"(~{format_currency_vn(annual_savings_gain)}/năm)."
            )
            context_lines.append(
                f"- Thặng dư mỗi tháng tăng từ {format_currency_vn(current_surplus)} "
                f"lên {format_currency_vn(new_monthly_surplus)}."
            )
            if "goal_name" in what_if_metrics:
                mb = what_if_metrics.get("months_before")
                ma = what_if_metrics.get("months_after")
                ms = what_if_metrics.get("months_saved")
                if mb is not None and ma is not None:
                    context_lines.append(
                        f"- Tác động lên mục tiêu [{what_if_metrics['goal_name']}] "
                        f"({format_currency_vn(what_if_metrics['goal_target_amount'])}): "
                        f"thời gian hoàn thành rút ngắn từ {mb} tháng xuống {ma} tháng (rút ngắn {ms} tháng)."
                    )
                elif ma is not None:
                    context_lines.append(
                        f"- Tác động lên mục tiêu [{what_if_metrics['goal_name']}]: "
                        f"giúp bạn bắt đầu tích lũy dương và đạt mục tiêu sau khoảng {ma} tháng."
                    )

    @staticmethod
    def _build_structured_ui_payloads(
        norm_query: NormalizedQuery,
        metrics: Dict[str, Any],
        evidence: List[Transaction],
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
        """
        Generates deterministic Web UI cards, executable actions, and follow-up chips
        from verified metrics (kept optional so Mobile clients remain 100% backward compatible).
        """
        is_en = _is_english_query(norm_query.original_query)
        summary_cards: List[Dict[str, Any]] = []
        suggested_actions: List[Dict[str, Any]] = []
        follow_ups: List[str] = []

        primary_scope = norm_query.temporal_scopes[0] if norm_query.temporal_scopes else None
        primary_day = None
        primary_month = None
        primary_year = None
        if primary_scope is not None:
            sd = primary_scope.start_date.date()
            ed = primary_scope.end_date.date()
            pk = str(primary_scope.period_key or "")
            if pk != "ALL":
                if sd == ed:
                    primary_day = sd.isoformat()
                elif sd.year == ed.year and sd.month == ed.month:
                    primary_month = f"{sd.year:04d}-{sd.month:02d}"
                elif sd.year == ed.year:
                    primary_year = f"{sd.year:04d}"
        primary_cat = norm_query.target_categories[0] if norm_query.target_categories else None
        primary_kw = norm_query.search_keywords[0] if norm_query.search_keywords else None

        # ---- 1. Summary Cards (2-3 highlight KPIs) ----
        if "what_if" in metrics:
            wi = metrics["what_if"]
            summary_cards.append(
                {
                    "label": "Monthly Savings Gain" if is_en else "Dư thêm / tháng",
                    "value": f"+{format_currency_vn(wi['monthly_savings_gain'])}",
                    "subtext": f"{wi['cut_pct']:.0f}% ({wi['target_label']})",
                    "tone": "positive",
                }
            )
            summary_cards.append(
                {
                    "label": "New Monthly Surplus" if is_en else "Thặng dư mới / tháng",
                    "value": format_currency_vn(wi["new_monthly_surplus"]),
                    "subtext": f"~{format_currency_vn(wi['annual_savings_gain'])}/{'yr' if is_en else 'năm'}",
                    "tone": "positive" if wi["new_monthly_surplus"] >= 0 else "warning",
                }
            )
            if wi.get("months_saved") is not None:
                summary_cards.append(
                    {
                        "label": "Goal Shortened" if is_en else "Rút ngắn mục tiêu",
                        "value": f"-{wi['months_saved']} {'mo' if is_en else 'tháng'}",
                        "subtext": f"{wi['months_before']} → {wi['months_after']} {'mo' if is_en else 'tháng'}",
                        "tone": "positive",
                    }
                )
        elif "weekday_breakdown" in metrics:
            wb = metrics["weekday_breakdown"]
            top_wd = wb[0] if wb else None
            if top_wd and top_wd.get("count", 0) > 0:
                summary_cards.append(
                    {
                        "label": "Most Frequent Day" if is_en else "Thứ chi nhiều nhất",
                        "value": top_wd["label"],
                        "subtext": f"{top_wd['count']} {'txns' if is_en else 'giao dịch'} · {format_currency_vn(top_wd['total_expense'])}",
                        "tone": "neutral",
                    }
                )
            exp_cnt = int(metrics.get("expense_transaction_count", metrics.get("transaction_count", 0)))
            summary_cards.append(
                {
                    "label": "Total Spending" if is_en else "Tổng chi tiêu",
                    "value": format_currency_vn(metrics.get("total_expense", 0.0)),
                    "subtext": primary_scope.label if primary_scope else "",
                    "tone": "neutral",
                }
            )
            summary_cards.append(
                {
                    "label": "Transactions" if is_en else "Số giao dịch",
                    "value": str(exp_cnt),
                    "subtext": f"{'Avg' if is_en else 'TB'} {format_currency_vn(metrics.get('average_expense', 0.0))}/{'txn' if is_en else 'lần'}",
                    "tone": "neutral",
                }
            )
        elif "day_type_comparison" in metrics:
            dtc = metrics["day_type_comparison"]
            summary_cards.append(
                {
                    "label": "Weekend Spend" if is_en else "Chi cuối tuần (T7–CN)",
                    "value": format_currency_vn(dtc["weekend_total"]),
                    "subtext": f"{dtc['weekend_share_pct']:.1f}% · {dtc['weekend_count']} {'txns' if is_en else 'giao dịch'}",
                    "tone": "warning" if dtc["higher_side"] == "weekend" else "neutral",
                }
            )
            summary_cards.append(
                {
                    "label": "Weekday Spend" if is_en else "Chi ngày thường (T2–T6)",
                    "value": format_currency_vn(dtc["weekday_total"]),
                    "subtext": f"{dtc['weekday_share_pct']:.1f}% · {dtc['weekday_count']} {'txns' if is_en else 'giao dịch'}",
                    "tone": "warning" if dtc["higher_side"] == "weekday" else "neutral",
                }
            )
            summary_cards.append(
                {
                    "label": "Higher Daily Avg" if is_en else "TB / ngày cao hơn",
                    "value": (
                        ("Weekend" if is_en else "Cuối tuần")
                        if dtc["weekend_daily_avg"] >= dtc["weekday_daily_avg"]
                        else ("Weekday" if is_en else "Ngày thường")
                    ),
                    "subtext": f"{format_currency_vn(max(dtc['weekend_daily_avg'], dtc['weekday_daily_avg']))}/{'day' if is_en else 'ngày'}",
                    "tone": "neutral",
                }
            )
        elif "periods_summary" in metrics and len(metrics["periods_summary"]) >= 2:
            p0 = metrics["periods_summary"][0]
            p1 = metrics["periods_summary"][1]
            diff = float(metrics.get("difference_amount") or 0.0)
            pct = float(metrics.get("percentage_change") or 0.0)
            _, is_inc_cmp, _ = BudgetRAGEngine._partition_categories_detailed(norm_query.target_categories)
            is_inc_cmp = is_inc_cmp or (norm_query.transaction_type == "income")
            p0_val = p0.get("total_income", 0.0) if is_inc_cmp else p0.get("total_expense", 0.0)
            p1_val = p1.get("total_income", 0.0) if is_inc_cmp else p1.get("total_expense", 0.0)
            p0_cnt = p0.get("income_transaction_count", p0["transaction_count"]) if is_inc_cmp else p0["transaction_count"]
            p1_cnt = p1.get("income_transaction_count", p1["transaction_count"]) if is_inc_cmp else p1["transaction_count"]
            summary_cards.append(
                {
                    "label": p0["label"],
                    "value": format_currency_vn(p0_val),
                    "subtext": f"{p0_cnt} {'txns' if is_en else 'giao dịch'}",
                    "tone": "neutral",
                }
            )
            summary_cards.append(
                {
                    "label": p1["label"],
                    "value": format_currency_vn(p1_val),
                    "subtext": f"{p1_cnt} {'txns' if is_en else 'giao dịch'}",
                    "tone": "neutral",
                }
            )
            if p1_val == 0 and p0_val > 0:
                change_subtext = "New this period" if is_en else "Mới phát sinh"
            elif p1_val == 0 and p0_val == 0:
                change_subtext = "No change" if is_en else "Không đổi"
            else:
                change_subtext = f"{pct:+.1f}%"
            summary_cards.append(
                {
                    "label": "Change" if is_en else "Biến động",
                    "value": f"{'+' if diff > 0 else ''}{format_currency_vn(diff)}",
                    "subtext": change_subtext,
                    "tone": ("positive" if diff >= 0 else "danger") if is_inc_cmp else ("danger" if diff > 0 else "positive"),
                }
            )
        elif "top_n_items" in metrics:
            top_items = metrics["top_n_items"]
            summary_cards.append(
                {
                    "label": f"Top {metrics.get('top_n', len(top_items))} {'Total' if is_en else 'Tổng cộng'}",
                    "value": format_currency_vn(metrics.get("top_n_total", 0.0)),
                    "subtext": f"{len(top_items)} {'items' if is_en else 'khoản chi'}",
                    "tone": "neutral",
                }
            )
            if top_items:
                summary_cards.append(
                    {
                        "label": "Largest Item" if is_en else "Khoản lớn nhất",
                        "value": format_currency_vn(top_items[0]["amount"]),
                        "subtext": top_items[0]["description"],
                        "tone": "warning",
                    }
                )
        else:
            _, is_inc_single, _ = BudgetRAGEngine._partition_categories_detailed(norm_query.target_categories)
            is_inc_single = is_inc_single or (norm_query.transaction_type == "income")
            tot_exp = float(metrics.get("total_expense") or 0.0)
            tot_inc = float(metrics.get("total_income") or 0.0)
            if is_inc_single:
                tx_cnt = int(metrics.get("income_transaction_count") or 0)
                avg_inc = round(tot_inc / tx_cnt, 2) if tx_cnt > 0 else 0.0
                tx_subtext = f"TB {format_currency_vn(avg_inc)}/{'txn' if is_en else 'lần'}" if tx_cnt > 0 else ""
                summary_cards.append(
                    {
                        "label": "Total Income" if is_en else "Tổng thu nhập",
                        "value": format_currency_vn(tot_inc),
                        "subtext": primary_scope.label if primary_scope else "",
                        "tone": "positive",
                    }
                )
            else:
                if norm_query.is_list_query and norm_query.include_all_types and "total_transaction_count" in metrics:
                    exp_cnt = int(metrics.get("expense_transaction_count", metrics.get("transaction_count") or 0))
                    inc_cnt = int(metrics.get("income_transaction_count") or 0)
                    tx_cnt = int(metrics["total_transaction_count"])
                    tx_subtext = f"{exp_cnt} {'exp' if is_en else 'chi'} · {inc_cnt} {'inc' if is_en else 'thu'}"
                else:
                    tx_cnt = int(metrics.get("transaction_count") or 0)
                    avg_exp = float(metrics.get("average_expense") or 0.0)
                    tx_subtext = f"TB {format_currency_vn(avg_exp)}/{'txn' if is_en else 'lần'}" if tx_cnt > 0 else ""
                summary_cards.append(
                    {
                        "label": "Total Spent" if is_en else "Tổng chi tiêu",
                        "value": format_currency_vn(tot_exp),
                        "subtext": primary_scope.label if primary_scope else "",
                        "tone": "neutral",
                    }
                )
            summary_cards.append(
                {
                    "label": "Transactions" if is_en else "Số giao dịch",
                    "value": str(tx_cnt),
                    "subtext": tx_subtext,
                    "tone": "neutral",
                }
            )
            if metrics.get("goals"):
                g0 = metrics["goals"][0]
                summary_cards.append(
                    {
                        "label": g0["name"],
                        "value": format_currency_vn(g0["target_amount"]),
                        "subtext": (
                            f"{'Feasible' if is_en else 'Khả thi'}"
                            if g0.get("feasible_at_current_pace")
                            else f"{'Gap' if is_en else 'Thiếu'} {format_currency_vn(g0.get('monthly_gap', 0))}/{'mo' if is_en else 'tháng'}"
                        ),
                        "tone": "positive" if g0.get("feasible_at_current_pace") else "warning",
                    }
                )
            elif metrics.get("max_expense", 0.0) > 0:
                max_exp_tx = max(
                    (t for t in evidence if not t.is_income),
                    key=lambda t: (t.amount, t.date),
                    default=None,
                )
                max_exp_desc = metrics.get("max_expense_description") or (
                    max_exp_tx.description if max_exp_tx else ""
                )
                summary_cards.append(
                    {
                        "label": "Highest Expense" if is_en else "Khoản lớn nhất",
                        "value": format_currency_vn(float(metrics["max_expense"])),
                        "subtext": max_exp_desc,
                        "tone": "neutral",
                    }
                )

        # ---- 2. Suggested Actions ----
        if evidence or primary_cat or primary_kw or primary_day or primary_month or primary_year:
            filter_payload: Dict[str, Any] = {}
            if primary_cat:
                filter_payload["category"] = primary_cat
            if primary_kw:
                filter_payload["search"] = primary_kw
            if primary_day:
                filter_payload["day"] = primary_day
            elif primary_month:
                filter_payload["month"] = primary_month
            elif primary_year:
                filter_payload["year"] = primary_year
            suggested_actions.append(
                {
                    "type": "filter_transactions",
                    "label": "View matching transactions" if is_en else "Lọc danh sách giao dịch",
                    "payload": filter_payload,
                }
            )

        # Suggest setting a budget cap when a concrete category has meaningful expense
        cap_cat = primary_cat
        cap_spend = float(metrics.get("total_expense") or 0.0)
        if not cap_cat and isinstance(metrics.get("category_breakdown"), dict) and metrics["category_breakdown"]:
            first_cat, first_val = next(iter(metrics["category_breakdown"].items()))
            if first_cat not in ("Income", "Transfer"):
                cap_cat = first_cat
                cap_spend = float(first_val)

        if cap_cat and cap_cat not in ("Income", "Transfer") and cap_spend >= 100_000:
            # Normalize multi-month scopes to monthly spend before suggesting a monthly cap
            cap_months = 1.0
            if primary_scope is not None:
                cap_days = max(1, (primary_scope.end_date.date() - primary_scope.start_date.date()).days + 1)
                if cap_days > 45:
                    cap_months = max(1.0, cap_days / 30.4375)
            monthly_cap_spend = cap_spend / cap_months
            # Suggest an actionable 10% tighter rounded monthly cap (nearest 50k)
            suggested_limit = max(100_000.0, round((monthly_cap_spend * 0.9) / 50_000.0) * 50_000.0)
            suggested_actions.append(
                {
                    "type": "set_cap",
                    "label": (
                        f"Set {cap_cat} cap {format_currency_vn(suggested_limit)}"
                        if is_en
                        else f"Đặt hạn mức {cap_cat} ({format_currency_vn(suggested_limit)})"
                    ),
                    "payload": {"category": cap_cat, "amount": suggested_limit},
                }
            )

        if norm_query.advisor_intent in ("goal", "what_if", "forecast", "leak") or metrics.get("goals"):
            suggested_actions.append(
                {
                    "type": "open_goal_planner",
                    "label": "Open Goal Planner" if is_en else "Mở lập kế hoạch mục tiêu",
                    "payload": {"tab": "goal"},
                }
            )

        # ---- 3. Contextual Follow-up Suggestions (2-3 chips) ----
        if norm_query.use_keyword_filter and primary_kw:
            if is_en:
                follow_ups = [
                    "List the top 5 most expensive items among those",
                    "Compare this with last month",
                    "What if I cut this by 50% — how much extra do I save monthly?",
                ]
            else:
                follow_ups = [
                    "Liệt kê 5 đơn đắt nhất trong đó",
                    "So sánh khoản này với tháng trước",
                    "Nếu cắt 50% khoản này thì mỗi tháng dư thêm bao nhiêu?",
                ]
        elif norm_query.is_comparative or norm_query.is_why_query:
            if is_en:
                follow_ups = [
                    "What are my top 5 largest expenses this month?",
                    "Do I spend more on weekends or weekdays?",
                    "With my current spending pace, can I reach my savings goal?",
                ]
            else:
                follow_ups = [
                    "Top 5 khoản chi lớn nhất tháng này là gì?",
                    "Cuối tuần hay ngày thường tôi tiêu tiền nhiều hơn?",
                    "Với tốc độ chi hiện tại, tôi có kịp đạt mục tiêu tiết kiệm không?",
                ]
        elif norm_query.advisor_intent in ("goal", "forecast", "leak"):
            if is_en:
                follow_ups = [
                    "If I cut recurring leaks by 50%, how many months faster will I reach my goal?",
                    "What are my top 5 largest expenses this quarter?",
                    "Do I spend more on weekends or weekdays?",
                ]
            else:
                follow_ups = [
                    "Nếu cắt 50% các khoản rò rỉ thì mỗi tháng dư thêm bao nhiêu, rút ngắn Goal được mấy tháng?",
                    "Top 5 khoản chi lớn nhất quý này là gì?",
                    "Cuối tuần hay ngày thường tôi tiêu tiền nhiều hơn?",
                ]
        else:
            if is_en:
                follow_ups = [
                    "Top 5 largest expenses this quarter",
                    "Do I spend more on weekends or weekdays?",
                    "Any Food expenses over 500k this month?",
                ]
            else:
                follow_ups = [
                    "Top 5 khoản chi lớn nhất quý này là gì?",
                    "Cuối tuần hay ngày thường tôi tiêu tiền nhiều hơn?",
                    "Tháng này có khoản Ăn uống nào trên 500k không?",
                ]

        return summary_cards[:3], suggested_actions[:3], follow_ups[:3]

    def _build_comparative_context(
        self,
        user_id: str,
        norm_query: NormalizedQuery,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> Tuple[str, Dict[str, Any], List[Transaction]]:
        """
        ADR 0008: Executes multi-period (2..N) deterministic SQL aggregation and retrieves comparative chunks.
        Enriched with root-cause merchant/outlier drivers for 'Tại sao?' explanations.
        """
        scopes = norm_query.temporal_scopes
        target_cats, is_income_query, include_income = self._partition_categories_detailed(norm_query.target_categories)
        query_cats = (
            list(target_cats) + (["Income"] if include_income and "Income" not in target_cats else [])
            if target_cats
            else None
        )
        target_cat_single = target_cats[0] if target_cats and len(target_cats) == 1 and not include_income else None

        period_metrics_list: List[Tuple[Any, Dict[str, Any]]] = []
        period_txs_list: List[List[Transaction]] = []
        all_chunks: List[AggregatedChunk] = []
        evidence: List[Transaction] = []

        per_period_evidence_limit = max(3, 10 // max(1, len(scopes)))
        query_for_embed = norm_query.rewritten_query or norm_query.original_query
        query_embedding, skip_vector = self._safe_embed_query(query_for_embed)

        for scope in scopes:
            m, period_txs, _merchants = self._resolve_hybrid_scope(
                user_id,
                scope,
                norm_query,
                query_cats,
                query_embedding=query_embedding if not skip_vector else None,
            )
            period_metrics_list.append((scope, m))
            period_txs_list.append(period_txs)

            if not skip_vector:
                vector_period = scope.period_key if _is_monthly_period_key(scope.period_key) else None
                all_chunks.extend(
                    self._safe_vector_query(
                        user_id,
                        query_for_embed,
                        top_k=2,
                        categories=target_cats,
                        period=vector_period,
                        query_embedding=query_embedding,
                    )
                )
            if is_income_query:
                income_txs = [t for t in period_txs if t.is_income]
                evidence.extend((income_txs or period_txs)[:per_period_evidence_limit])
            else:
                exp_txs = [t for t in period_txs if not t.is_income]
                evidence.extend((exp_txs or period_txs)[:per_period_evidence_limit])

        # Primary delta between first two scopes (newest vs previous) for backward compatibility
        scope_a, metrics_a = period_metrics_list[0]
        scope_b, metrics_b = period_metrics_list[1]
        metric_key = "total_income" if is_income_query else "total_expense"
        tot_a = metrics_a[metric_key]
        tot_b = metrics_b[metric_key]
        diff = tot_a - tot_b
        pct_change = (diff / tot_b * 100) if tot_b > 0 else 0.0

        comparative_metrics: Dict[str, Any] = {
            "difference_amount": diff,
            "percentage_change": round(pct_change, 2),
            "target_category": "Income" if is_income_query else target_cat_single,
            "target_categories": norm_query.target_categories or [],
            "periods_summary": [],
        }

        context_lines = ["### SỐ LIỆU ĐỐI CHIẾU ĐA KỲ XÁC THỰC (VERIFIED MULTI-PERIOD METRICS):"]
        for idx, (scope, m) in enumerate(period_metrics_list):
            comparative_metrics[f"period_{scope.period_key}"] = m
            period_entry: Dict[str, Any] = {
                "period_key": scope.period_key,
                "label": scope.label,
                "total_expense": m["total_expense"],
                "transaction_count": m["transaction_count"],
                "total_income": m["total_income"],
                "net_savings": m["net_savings"],
            }
            if idx + 1 < len(period_metrics_list):
                next_tot = period_metrics_list[idx + 1][1][metric_key]
                step_diff = m[metric_key] - next_tot
                step_pct = (step_diff / next_tot * 100) if next_tot > 0 else 0.0
                period_entry["delta_vs_next"] = step_diff
                period_entry["pct_vs_next"] = round(step_pct, 2)
            comparative_metrics["periods_summary"].append(period_entry)

            if is_income_query:
                context_lines.append(
                    f"- {scope.label}: Tổng thu nhập {format_currency_vn(m['total_income'])} "
                    f"(Tổng chi {format_currency_vn(m['total_expense'])})"
                )
            else:
                context_lines.append(
                    f"- {scope.label}: Tổng chi tiêu {format_currency_vn(m['total_expense'])} "
                    f"({m['transaction_count']} giao dịch)"
                )

        context_lines.append(
            f"- Chênh lệch ({scope_a.label} so với {scope_b.label}): "
            f"{format_currency_vn(diff)} (Tăng/giảm {pct_change:+.2f}%)"
        )

        # Root-cause breakdown ("Tại sao?" or comparative variance analysis)
        if not is_income_query and len(period_txs_list) >= 2:
            drivers = self._compute_root_cause_drivers(period_txs_list[0], period_txs_list[1])
            if drivers:
                comparative_metrics["root_cause_drivers"] = drivers
                context_lines.append("\n### PHÂN TÍCH NGUYÊN NHÂN BIẾN ĐỘNG THEO THƯƠNG HIỆU/KHOẢN CHI (ROOT-CAUSE DRIVERS):")
                for d in drivers:
                    sign = "+" if d["delta"] > 0 else ""
                    context_lines.append(
                        f"- {d['merchant']} ({d['category']}): {scope_a.label} {format_currency_vn(d['current_amount'])} "
                        f"({d['current_count']} lần) vs {scope_b.label} {format_currency_vn(d['previous_amount'])} "
                        f"({d['previous_count']} lần) -> Chênh lệch {sign}{format_currency_vn(d['delta'])}"
                    )

        # Path C: Advisor / Goals / What-if enrichment even on comparative turns
        if norm_query.advisor_intent is not None:
            self._enrich_with_advisor_context(
                user_id,
                norm_query,
                scope_a,
                comparative_metrics,
                period_txs_list[0],
                context_lines,
                history=history,
            )

        context_lines.extend(["", "### CÁC TÓM TẮT TRÍCH XUẤT TỪ VECTOR STORE:"])

        seen_chunk_ids: Set[str] = set()
        for c in all_chunks:
            if c.id not in seen_chunk_ids:
                context_lines.append(f"- {c.text_content}")
                seen_chunk_ids.add(c.id)

        return "\n".join(context_lines), comparative_metrics, evidence

    def _build_standard_context(
        self,
        user_id: str,
        norm_query: NormalizedQuery,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> Tuple[str, Dict[str, Any], List[Transaction]]:
        """
        Executes single-period deterministic SQL aggregation, hybrid merchant/semantic search,
        Top-N ranking, weekend-vs-weekday analysis, and advisor/goals enrichment.
        """
        primary_scope = norm_query.temporal_scopes[0]
        target_cats, is_income_query, include_income = self._partition_categories_detailed(norm_query.target_categories)
        query_cats = (
            list(target_cats) + (["Income"] if include_income and "Income" not in target_cats else [])
            if target_cats
            else None
        )
        query_for_embed = norm_query.rewritten_query or norm_query.original_query

        metrics, period_txs, merchant_breakdown = self._resolve_hybrid_scope(
            user_id,
            primary_scope,
            norm_query,
            query_cats,
        )

        skip_vector_chunks = (
            norm_query.is_list_query
            or (
                norm_query.intent == "metric_lookup"
                and not norm_query.semantic_concepts
                and not norm_query.is_why_query
            )
        )
        chunks: List[AggregatedChunk] = []
        if not skip_vector_chunks:
            vector_period = (
                primary_scope.period_key
                if _is_monthly_period_key(primary_scope.period_key)
                else None
            )
            chunks = self._safe_vector_query(
                user_id,
                query_for_embed,
                top_k=4,
                categories=target_cats,
                period=vector_period,
            )

        selected_list_txs: List[Transaction] = []
        if norm_query.top_n:
            want_income_top = norm_query.transaction_type == "income" or is_income_query
            top_pool = (
                [t for t in period_txs if t.is_income]
                if want_income_top
                else [t for t in period_txs if not t.is_income]
            )
            sort_desc = norm_query.sort_by != "amount_asc"
            top_sorted = sorted(
                top_pool,
                key=lambda t: (t.amount, t.date),
                reverse=sort_desc,
            )
            evidence = list(top_sorted[: norm_query.top_n])
            if norm_query.is_list_query:
                metrics["total_matched_transactions"] = len(top_pool)
        elif norm_query.is_list_query:
            if norm_query.transaction_type == "income" or (is_income_query and norm_query.transaction_type != "all"):
                selected_list_txs = [t for t in period_txs if t.is_income]
            elif norm_query.transaction_type == "expense":
                selected_list_txs = [t for t in period_txs if not t.is_income]
            elif norm_query.include_all_types or norm_query.transaction_type == "all" or (include_income and bool(target_cats)):
                selected_list_txs = list(period_txs)
            else:
                selected_list_txs = [t for t in period_txs if not t.is_income]
            evidence = list(selected_list_txs[:500])
            metrics["total_matched_transactions"] = len(selected_list_txs)
        elif is_income_query:
            income_txs = [t for t in period_txs if t.is_income]
            evidence = list((income_txs or period_txs)[:10])
        elif include_income and target_cats:
            evidence = list(period_txs[:15])
        elif norm_query.use_keyword_filter or norm_query.min_amount is not None or norm_query.max_amount is not None:
            exp_txs = [t for t in period_txs if not t.is_income]
            evidence = list((exp_txs or period_txs)[:15])
        else:
            evidence = list(period_txs[:10])

        exp_tx_count = int(metrics.get("expense_transaction_count", metrics.get("transaction_count", 0)))
        inc_tx_count = int(metrics.get("income_transaction_count", 0))
        total_tx_count = int(metrics.get("total_transaction_count", exp_tx_count + inc_tx_count))
        metrics.setdefault("expense_transaction_count", exp_tx_count)
        metrics.setdefault("income_transaction_count", inc_tx_count)
        metrics.setdefault("total_transaction_count", total_tx_count)
        metrics.setdefault("total_matched_transactions", len(selected_list_txs) if norm_query.is_list_query else len(period_txs))

        context_lines = [
            "### SỐ LIỆU ĐỐI CHIẾU XÁC THỰC (VERIFIED METRICS):",
            f"- Thời gian: {primary_scope.label}",
        ]
        if norm_query.target_categories:
            context_lines.append(
                f"- Bộ lọc danh mục đã áp dụng: {', '.join(norm_query.target_categories)}"
            )
        context_lines.extend(
            [
                f"- Tổng chi tiêu: {format_currency_vn(metrics['total_expense'])}",
                f"- Số lượng giao dịch chi tiêu: {exp_tx_count}",
            ]
        )
        is_scoped_expense = bool(
            (norm_query.target_categories or norm_query.use_keyword_filter or norm_query.excluded_categories)
            and not is_income_query
            and not include_income
            and not norm_query.include_all_types
        )
        if (not is_scoped_expense) and (inc_tx_count > 0 or norm_query.include_all_types or is_income_query):
            context_lines.append(f"- Số lượng giao dịch thu nhập: {inc_tx_count}")
            context_lines.append(
                f"- Tổng số giao dịch trong kỳ (chi + thu): {total_tx_count} giao dịch ({exp_tx_count} chi tiêu, {inc_tx_count} thu nhập)"
            )
        context_lines.extend(
            [
                f"- Chi tiêu trung bình: {format_currency_vn(metrics['average_expense'])}",
                f"- Khoản chi lớn nhất: {format_currency_vn(metrics['max_expense'])}",
            ]
        )
        if not is_scoped_expense:
            context_lines.extend(
                [
                    f"- Tổng thu nhập: {format_currency_vn(metrics['total_income'])}",
                    f"- Số dư tiết kiệm: {format_currency_vn(metrics['net_savings'])} ({metrics['savings_rate_pct']:.2f}%)",
                ]
            )

        # Active filters metadata
        if norm_query.use_keyword_filter and (norm_query.search_keywords or norm_query.semantic_concepts):
            metrics["applied_keywords"] = norm_query.search_keywords
            if norm_query.semantic_concepts:
                metrics["applied_semantic_concepts"] = norm_query.semantic_concepts
            context_lines.append(
                f"- Bộ lọc từ khóa/thương hiệu: {', '.join(norm_query.search_keywords or norm_query.semantic_concepts)}"
            )
        if norm_query.min_amount is not None or norm_query.max_amount is not None:
            metrics["amount_filter"] = {
                "min_amount": norm_query.min_amount,
                "max_amount": norm_query.max_amount,
            }
            bounds = []
            if norm_query.min_amount is not None:
                bounds.append(f">= {format_currency_vn(norm_query.min_amount)}")
            if norm_query.max_amount is not None:
                bounds.append(f"<= {format_currency_vn(norm_query.max_amount)}")
            context_lines.append(f"- Bộ lọc khoảng tiền: {' và '.join(bounds)}")
        if norm_query.day_type in ("weekend", "weekday"):
            lbl = "Cuối tuần (Thứ 7, Chủ nhật)" if norm_query.day_type == "weekend" else "Ngày thường (Thứ 2 - Thứ 6)"
            context_lines.append(f"- Bộ lọc ngày trong tuần: {lbl}")
        if norm_query.excluded_categories:
            metrics["excluded_categories"] = list(norm_query.excluded_categories)
            context_lines.append(
                f"- Loại trừ danh mục: {', '.join(norm_query.excluded_categories)}"
            )
        if norm_query.excluded_keywords:
            metrics["excluded_keywords"] = list(norm_query.excluded_keywords)
            context_lines.append(
                f"- Loại trừ từ khóa: {', '.join(norm_query.excluded_keywords)}"
            )
        if norm_query.weekdays:
            wd_labels = {0: "Thứ 2", 1: "Thứ 3", 2: "Thứ 4", 3: "Thứ 5", 4: "Thứ 6", 5: "Thứ 7", 6: "Chủ nhật"}
            context_lines.append(
                f"- Bộ lọc thứ trong tuần: {', '.join(wd_labels.get(w, str(w)) for w in norm_query.weekdays)}"
            )

        # Deterministic grouped breakdown (month / day / weekday / category / merchant)
        _vn_wd_names = {
            0: "Thứ Hai",
            1: "Thứ Ba",
            2: "Thứ Tư",
            3: "Thứ Năm",
            4: "Thứ Sáu",
            5: "Thứ Bảy",
            6: "Chủ Nhật",
        }
        if norm_query.group_by == "weekday":
            wd_source = (
                [t for t in period_txs if t.is_income]
                if is_income_query
                else ([t for t in period_txs if not t.is_income] if not norm_query.include_all_types else list(period_txs))
            )
            wd_map: Dict[int, Dict[str, Any]] = {
                wd: {
                    "weekday": wd,
                    "key": f"wd_{wd}",
                    "label": _vn_wd_names[wd],
                    "count": 0,
                    "total_expense": 0.0,
                    "total_income": 0.0,
                    "_dates": set(),
                }
                for wd in range(7)
            }
            for tx in wd_source:
                wd = tx.date.weekday()
                entry = wd_map[wd]
                entry["count"] += 1
                entry["_dates"].add(tx.date.date())
                if tx.is_income:
                    entry["total_income"] = round(entry["total_income"] + tx.amount, 2)
                else:
                    entry["total_expense"] = round(entry["total_expense"] + tx.amount, 2)
            weekday_list = []
            for entry in wd_map.values():
                active_days = len(entry.pop("_dates"))
                entry["active_days"] = active_days
                weekday_list.append(entry)
            weekday_list.sort(
                key=lambda x: (x["count"], x["total_expense"], x["total_income"]),
                reverse=True,
            )
            metrics["grouped_breakdown"] = weekday_list
            metrics["weekday_breakdown"] = weekday_list
            context_lines.append("\n### THỐNG KÊ PHÂN BỐ THEO THỨ TRONG TUẦN (DETERMINISTIC SQL — ĐỦ 7 THỨ T2-CN):")
            for row in weekday_list:
                if is_income_query:
                    context_lines.append(
                        f"- {row['label']}: {row['count']} giao dịch ({row['active_days']} ngày) | "
                        f"Thu nhập {format_currency_vn(row['total_income'])}"
                    )
                else:
                    context_lines.append(
                        f"- {row['label']}: {row['count']} giao dịch ({row['active_days']} ngày) | "
                        f"Chi tiêu {format_currency_vn(row['total_expense'])}"
                    )
        elif norm_query.group_by:
            grouped_map: Dict[str, Dict[str, Any]] = {}
            for tx in period_txs:
                if norm_query.group_by == "month":
                    gk = tx.date.strftime("%Y-%m")
                    gl = f"Tháng {tx.date.strftime('%m/%Y')}"
                elif norm_query.group_by == "day":
                    gk = tx.date.strftime("%Y-%m-%d")
                    gl = f"{tx.date.strftime('%d/%m/%Y')} ({_vn_wd_names[tx.date.weekday()]})"
                elif norm_query.group_by == "category":
                    gk = tx.category
                    gl = tx.category
                else:
                    gk = _merchant_group_key(tx)
                    gl = _merchant_label(tx)
                entry = grouped_map.get(gk)
                if entry is None:
                    entry = {"key": gk, "label": gl, "count": 0, "total_expense": 0.0, "total_income": 0.0}
                    grouped_map[gk] = entry
                entry["count"] += 1
                if tx.is_income:
                    entry["total_income"] = round(entry["total_income"] + tx.amount, 2)
                else:
                    entry["total_expense"] = round(entry["total_expense"] + tx.amount, 2)
            grouped_list = sorted(
                grouped_map.values(),
                key=lambda x: (x["total_expense"], x["total_income"]),
                reverse=True,
            )
            metrics["grouped_breakdown"] = grouped_list
            context_lines.append(f"\n### THỐNG KÊ NHÓM THEO {norm_query.group_by.upper()} (DETERMINISTIC SQL):")
            for row in grouped_list[:24]:
                context_lines.append(
                    f"- {row['label']}: Chi tiêu {format_currency_vn(row['total_expense'])} | "
                    f"Thu nhập {format_currency_vn(row['total_income'])} ({row['count']} giao dịch)"
                )

        if (not target_cats or len(target_cats) > 1) and metrics.get("category_breakdown"):
            context_lines.append("- Cơ cấu chi tiêu danh mục:")
            for cname, ctotal in metrics["category_breakdown"].items():
                context_lines.append(f"  + {cname}: {format_currency_vn(ctotal)}")

        # Merchant/keyword breakdown when filtering by merchant/concept or asking Why
        if merchant_breakdown and (norm_query.use_keyword_filter or norm_query.is_why_query):
            metrics["merchant_breakdown"] = list(merchant_breakdown.values())
            context_lines.append("\n### CHI TIẾT THEO THƯƠNG HIỆU / NỘI DUNG (MERCHANT BREAKDOWN):")
            for item in merchant_breakdown.values():
                context_lines.append(
                    f"- {item['label']} ({item['category']}): {format_currency_vn(item['total'])} ({item['count']} giao dịch)"
                )

        # Top-N ranking block
        if norm_query.top_n:
            top_items = [
                {
                    "rank": idx + 1,
                    "id": tx.id,
                    "date": tx.date.strftime("%d/%m/%Y"),
                    "description": tx.description or tx.category,
                    "category": tx.category,
                    "amount": float(tx.amount),
                }
                for idx, tx in enumerate(evidence[: norm_query.top_n])
            ]
            metrics["top_n"] = norm_query.top_n
            metrics["top_n_total"] = round(sum(it["amount"] for it in top_items), 2)
            metrics["top_n_items"] = top_items
            top_kind = "KHOẢN THU" if (norm_query.transaction_type == "income" or is_income_query) else "KHOẢN CHI"
            top_dir = "NHỎ NHẤT" if norm_query.sort_by == "amount_asc" else "LỚN NHẤT"
            context_lines.append(f"\n### XẾP HẠNG TOP {norm_query.top_n} {top_kind} {top_dir}:")
            for it in top_items:
                context_lines.append(
                    f"- #{it['rank']} [{it['date']}] {it['description']} ({it['category']}): {format_currency_vn(it['amount'])}"
                )
            context_lines.append(f"- Tổng Top {len(top_items)}: {format_currency_vn(metrics['top_n_total'])}")

        # Weekend vs Weekday comparison block (derived strictly from already-filtered period_txs)
        if norm_query.day_type == "compare":
            exp_all = [t for t in period_txs if not t.is_income]
            wknd_txs = [t for t in exp_all if t.date.weekday() >= 5]
            wkdy_txs = [t for t in exp_all if t.date.weekday() < 5]
            wknd_days = len({t.date.date() for t in wknd_txs})
            wkdy_days = len({t.date.date() for t in wkdy_txs})
            wknd_tot = round(sum(t.amount for t in wknd_txs), 2)
            wkdy_tot = round(sum(t.amount for t in wkdy_txs), 2)
            combined = wknd_tot + wkdy_tot
            wknd_share = round((wknd_tot / combined * 100.0), 2) if combined > 0 else 0.0
            wkdy_share = round((wkdy_tot / combined * 100.0), 2) if combined > 0 else 0.0
            wknd_daily = round(wknd_tot / wknd_days, 2) if wknd_days > 0 else 0.0
            wkdy_daily = round(wkdy_tot / wkdy_days, 2) if wkdy_days > 0 else 0.0
            higher_side = "weekend" if wknd_tot > wkdy_tot else "weekday"
            dtc = {
                "weekend_total": wknd_tot,
                "weekend_count": len(wknd_txs),
                "weekend_active_days": wknd_days,
                "weekend_daily_avg": wknd_daily,
                "weekend_share_pct": wknd_share,
                "weekday_total": wkdy_tot,
                "weekday_count": len(wkdy_txs),
                "weekday_active_days": wkdy_days,
                "weekday_daily_avg": wkdy_daily,
                "weekday_share_pct": wkdy_share,
                "difference_amount": round(wknd_tot - wkdy_tot, 2),
                "higher_side": higher_side,
            }
            metrics["day_type_comparison"] = dtc
            context_lines.append("\n### SO SÁNH CHI TIÊU CUỐI TUẦN VS NGÀY THƯỜNG (WEEKEND VS WEEKDAY):")
            context_lines.append(
                f"- Cuối tuần (Thứ 7 & Chủ nhật): Tổng {format_currency_vn(wknd_tot)} ({wknd_share:.1f}%), "
                f"{dtc['weekend_count']} giao dịch, TB {format_currency_vn(wknd_daily)}/ngày có chi tiêu."
            )
            context_lines.append(
                f"- Ngày thường (Thứ 2 - Thứ 6): Tổng {format_currency_vn(wkdy_tot)} ({wkdy_share:.1f}%), "
                f"{dtc['weekday_count']} giao dịch, TB {format_currency_vn(wkdy_daily)}/ngày có chi tiêu."
            )
            context_lines.append(
                f"- Chênh lệch (Cuối tuần - Ngày thường): {format_currency_vn(dtc['difference_amount'])} "
                f"(Nhóm chi nhiều hơn theo tổng tiền: {'Cuối tuần' if higher_side == 'weekend' else 'Ngày thường'})."
            )

        if not period_txs:
            all_user_txs = self.db.get_transactions(user_id)
            if all_user_txs:
                avail_months = sorted({t.date.strftime("%Y-%m") for t in all_user_txs})
                context_lines.append(
                    f"- Ghi chú: Không có giao dịch khớp điều kiện trong kỳ được hỏi. Các tháng hiện có dữ liệu: {', '.join(avail_months)}."
                )

        q_low_caps = norm_query.original_query.lower()
        mentions_caps = any(
            kw in q_low_caps for kw in ("hạn mức", "han muc", "ngân sách", "ngan sach", "cap", "caps", "limit", "budget")
        )
        is_monthly_scope = _is_monthly_period_key(primary_scope.period_key)
        is_filtered_subset = bool(
            norm_query.use_keyword_filter
            or norm_query.min_amount is not None
            or norm_query.max_amount is not None
            or norm_query.day_type in ("weekend", "weekday")
            or norm_query.weekdays
        )
        should_show_caps = (
            (self.budget_caps_provider is not None)
            and (not norm_query.is_list_query or mentions_caps)
            and (is_monthly_scope or mentions_caps)
        )
        if should_show_caps and self.budget_caps_provider is not None:
            try:
                caps = self.budget_caps_provider(user_id) or {}
            except Exception as exc:
                logger.warning("Failed to fetch budget caps for user '%s': %s", user_id, exc)
                caps = {}

            if caps:
                excl_lower = {c.lower() for c in norm_query.excluded_categories}
                caps_header_label = "### HẠN MỨC NGÂN SÁCH (BUDGET CAPS):"
                if is_monthly_scope:
                    if is_filtered_subset or bool(target_cats):
                        full_month_metrics = self.db.compute_period_metrics(
                            user_id,
                            primary_scope.start_date,
                            primary_scope.end_date,
                        )
                        breakdown = dict(full_month_metrics.get("category_breakdown") or {})
                    else:
                        breakdown = dict(metrics.get("category_breakdown") or {})
                else:
                    curr_now = self.reference_time
                    curr_month_key = curr_now.strftime("%Y-%m")
                    cm_start, cm_end = get_month_range(curr_now.year, curr_now.month)
                    full_month_metrics = self.db.compute_period_metrics(
                        user_id,
                        cm_start,
                        cm_end,
                    )
                    breakdown = dict(full_month_metrics.get("category_breakdown") or {})
                    caps_header_label = f"### HẠN MỨC NGÂN SÁCH THÁNG HIỆN TẠI ({curr_month_key}):"

                caps_summary: Dict[str, Dict[str, float]] = {}
                cap_lines: List[str] = []
                for cap_cat, raw_limit in caps.items():
                    if cap_cat.lower() in excl_lower:
                        continue
                    cap_limit = float(raw_limit)
                    spent_val = float(breakdown.get(cap_cat, 0.0))
                    remaining = round(cap_limit - spent_val, 2)
                    util_pct = round((spent_val / cap_limit * 100), 2) if cap_limit > 0 else 0.0
                    caps_summary[cap_cat] = {
                        "limit": cap_limit,
                        "spent": spent_val,
                        "remaining": remaining,
                        "utilization_pct": util_pct,
                    }
                    status_lbl = (
                        "Vượt hạn mức"
                        if cap_limit > 0 and spent_val > cap_limit
                        else ("Cảnh báo >=80%" if cap_limit > 0 and util_pct >= 80.0 else "Trong hạn mức")
                    )
                    cap_lines.append(
                        f"- {cap_cat}: Hạn mức {format_currency_vn(cap_limit)} | "
                        f"Đã chi {format_currency_vn(spent_val)} ({util_pct:.1f}%) | "
                        f"Còn lại {format_currency_vn(remaining)} [{status_lbl}]"
                    )
                if cap_lines:
                    context_lines.append(f"\n{caps_header_label}")
                    context_lines.extend(cap_lines)
                    metrics["budget_caps"] = caps_summary

        # Path C: Advisor / Goals / What-if enrichment
        self._enrich_with_advisor_context(
            user_id,
            norm_query,
            primary_scope,
            metrics,
            period_txs,
            context_lines,
            history=history,
        )

        # Explicit verified SQL transaction list when user asks to list/count transactions
        if norm_query.is_list_query:
            context_lines.append("\n### DANH SÁCH GIAO DỊCH XÁC THỰC TỪ CƠ SỞ DỮ LIỆU (SQL):")
            if not selected_list_txs:
                context_lines.append("- Không có giao dịch nào trong kỳ này.")
            elif len(selected_list_txs) <= 50:
                metrics["displayed_in_reply_count"] = len(selected_list_txs)

                def _fmt_list_row(idx_num: int, tx_item: Transaction) -> str:
                    kind_lbl = "Thu" if tx_item.is_income else "Chi"
                    sign = "+" if tx_item.is_income else "-"
                    desc = (tx_item.description or tx_item.category).strip()
                    wd = tx_item.date.weekday()
                    day_group = "Cuối tuần" if wd >= 5 else "Ngày thường"
                    wd_tag = f" - {_vn_wd_names[wd]}, {day_group}"
                    return (
                        f"- [{tx_item.date.strftime('%d/%m/%Y')}{wd_tag}] "
                        f"({kind_lbl}) {tx_item.category} | {desc}: {sign}{format_currency_vn(tx_item.amount)}"
                    )

                if norm_query.day_type == "compare":
                    wkdy_rows = [tx for tx in selected_list_txs if tx.date.weekday() < 5]
                    wknd_rows = [tx for tx in selected_list_txs if tx.date.weekday() >= 5]
                    context_lines.append(f"#### 1. Ngày thường (Thứ Hai - Thứ Sáu) — {len(wkdy_rows)} giao dịch:")
                    if wkdy_rows:
                        for idx, tx in enumerate(wkdy_rows, start=1):
                            context_lines.append(_fmt_list_row(idx, tx))
                    else:
                        context_lines.append("- Không có giao dịch trong ngày thường.")
                    context_lines.append(f"#### 2. Cuối tuần (Thứ Bảy - Chủ Nhật) — {len(wknd_rows)} giao dịch:")
                    if wknd_rows:
                        for idx, tx in enumerate(wknd_rows, start=1):
                            context_lines.append(_fmt_list_row(idx, tx))
                    else:
                        context_lines.append("- Không có giao dịch trong cuối tuần.")
                else:
                    for idx, tx in enumerate(selected_list_txs, start=1):
                        context_lines.append(_fmt_list_row(idx, tx))
            else:
                metrics["displayed_in_reply_count"] = min(len(selected_list_txs), 500)
                cat_counts = metrics.get("category_counts") or {}
                if cat_counts:
                    context_lines.append("- Tổng hợp số lượng giao dịch chi theo danh mục:")
                    for cname, ccnt in sorted(cat_counts.items(), key=lambda kv: kv[1], reverse=True):
                        ctot = float((metrics.get("category_breakdown") or {}).get(cname, 0.0))
                        context_lines.append(f"  + {cname}: {ccnt} giao dịch ({format_currency_vn(ctot)})")
                context_lines.append(
                    f"- Có tổng cộng {len(selected_list_txs)} giao dịch khớp yêu cầu. "
                    "Hệ thống sẽ tự động nối bảng danh sách đầy đủ các giao dịch ngay phía dưới câu trả lời của bạn. "
                    "Bạn CHỈ cần viết phần tổng kết ngắn gọn (tổng số giao dịch, tổng chi/thu, cơ cấu danh mục nổi bật), "
                    "KHÔNG tự liệt kê lại từng giao dịch lẻ và KHÔNG nhắc đến mục dẫn chứng riêng bên dưới."
                )

        if chunks:
            context_lines.extend(
                [
                    "",
                    "### CÁC TÓM TẮT TRÍCH XUẤT TỪ VECTOR STORE (chỉ mang tính tham khảo ngữ cảnh; nếu có chênh lệch luôn ưu tiên SỐ LIỆU ĐỐI CHIẾU XÁC THỰC):",
                ]
            )
            for c in chunks:
                context_lines.append(f"- {c.text_content}")

        if norm_query.intent == "anomaly_check":
            anomalies = self.anomaly_detector.detect_anomalies(period_txs)
            if anomalies:
                seen_ids = {t.id for t in evidence}
                context_lines.append("\n### CẢNH BÁO CHI TIÊU BẤT THƯỜNG (STATISTICAL ANOMALIES):")
                anomaly_facts: List[Dict[str, Any]] = []
                for a in anomalies[:3]:
                    context_lines.append(f"- {a.message}")
                    anomaly_facts.append(
                        {
                            "transaction_id": a.transaction.id,
                            "amount": a.transaction.amount,
                            "category_mean": a.category_mean,
                            "z_score": a.z_score,
                        }
                    )
                    if a.transaction.id not in seen_ids:
                        evidence.insert(0, a.transaction)
                        seen_ids.add(a.transaction.id)
                metrics["anomalies"] = anomaly_facts

        return "\n".join(context_lines), metrics, evidence

    @staticmethod
    def _build_transaction_list_markdown(
        evidence: List[Transaction],
        total_matched: int,
        is_english: bool = False,
    ) -> str:
        """Builds a clean Markdown pipe table containing all verified SQL list rows."""
        if not evidence:
            return ""

        def _esc(val: str) -> str:
            return " ".join((val or "").replace("\r", " ").replace("\n", " ").split()).replace("|", "\\|")

        if is_english:
            if total_matched > len(evidence):
                heading = (
                    f"### Latest {len(evidence)} of {total_matched} Transactions\n"
                    f"*(Showing up to {len(evidence)} transactions in chat; view all {total_matched} in the Transactions tab)*"
                )
            else:
                heading = f"### Complete List of {len(evidence)} Transactions"
            rows = [
                heading,
                "",
                "| # | Date | Type | Category | Description | Amount |",
                "|---:|:---:|:---:|---|---|---:|",
            ]
            for idx, tx in enumerate(evidence, start=1):
                kind_lbl = "Income" if tx.is_income else "Expense"
                sign = "+" if tx.is_income else "-"
                cat = _esc(tx.category)
                desc = _esc(tx.description or tx.category)
                rows.append(
                    f"| {idx} | {tx.date.strftime('%d/%m/%Y')} | {kind_lbl} | {cat} | {desc} | {sign}{format_currency_vn(tx.amount)} |"
                )
            return "\n".join(rows)

        if total_matched > len(evidence):
            heading = (
                f"### Danh sách {len(evidence)}/{total_matched} giao dịch gần nhất\n"
                f"*(Hiển thị tối đa {len(evidence)} giao dịch trong khung chat; bạn có thể xem đầy đủ {total_matched} giao dịch tại mục Giao dịch)*"
            )
        else:
            heading = f"### Danh sách đầy đủ {len(evidence)} giao dịch"
        rows = [
            heading,
            "",
            "| # | Ngày | Loại | Danh mục | Mô tả | Số tiền |",
            "|---:|:---:|:---:|---|---|---:|",
        ]
        for idx, tx in enumerate(evidence, start=1):
            kind_lbl = "Thu" if tx.is_income else "Chi"
            sign = "+" if tx.is_income else "-"
            cat = _esc(tx.category)
            desc = _esc(tx.description or tx.category)
            rows.append(
                f"| {idx} | {tx.date.strftime('%d/%m/%Y')} | {kind_lbl} | {cat} | {desc} | {sign}{format_currency_vn(tx.amount)} |"
            )
        return "\n".join(rows)

    @staticmethod
    def _build_deterministic_fallback_answer(
        norm_query: NormalizedQuery,
        metrics: Dict[str, Any],
        evidence: List[Transaction],
    ) -> str:
        """
        ADR 0010 Step 4: Emits a verified deterministic statistical summary with a raw
        transaction list whenever the LLM fails the verification gate after retries.
        """
        lines = ["Số liệu đối chiếu trực tiếp từ hệ thống (đã xác thực 100% từ cơ sở dữ liệu):"]

        if "what_if" in metrics:
            wi = metrics["what_if"]
            lines.append(
                f"- Kịch bản cắt giảm {wi['cut_pct']:.0f}% [{wi['target_label']}] "
                f"(mức chi {format_currency_vn(wi['monthly_target_spend'])}/tháng): "
                f"dư thêm {format_currency_vn(wi['monthly_savings_gain'])}/tháng "
                f"(~{format_currency_vn(wi['annual_savings_gain'])}/năm)."
            )
            lines.append(
                f"- Thặng dư dự kiến mới: {format_currency_vn(wi['new_monthly_surplus'])}/tháng."
            )
            if wi.get("months_saved") is not None:
                lines.append(
                    f"- Mục tiêu {wi['goal_name']}: rút ngắn từ {wi['months_before']} tháng xuống "
                    f"{wi['months_after']} tháng (rút ngắn {wi['months_saved']} tháng)."
                )
        elif "weekday_breakdown" in metrics:
            scope_label = norm_query.temporal_scopes[0].label if norm_query.temporal_scopes else ""
            if scope_label:
                lines.append(f"- Thời gian: {scope_label}")
            exp_cnt = int(metrics.get("expense_transaction_count", metrics.get("transaction_count", 0)))
            lines.append(
                f"- Tổng chi tiêu: {format_currency_vn(metrics.get('total_expense', 0.0))} ({exp_cnt} giao dịch)"
            )
            lines.append("- Phân bố theo thứ trong tuần (sắp xếp theo số giao dịch giảm dần):")
            for row in metrics["weekday_breakdown"]:
                lines.append(
                    f"  + {row['label']}: {row['count']} giao dịch ({row['active_days']} ngày) — "
                    f"{format_currency_vn(row['total_expense'])}"
                )
        elif "day_type_comparison" in metrics:
            dtc = metrics["day_type_comparison"]
            lines.append(
                f"- Cuối tuần (T7–CN): {format_currency_vn(dtc['weekend_total'])} "
                f"({dtc['weekend_share_pct']:.1f}%, {dtc['weekend_count']} giao dịch, TB {format_currency_vn(dtc['weekend_daily_avg'])}/ngày)"
            )
            lines.append(
                f"- Ngày thường (T2–T6): {format_currency_vn(dtc['weekday_total'])} "
                f"({dtc['weekday_share_pct']:.1f}%, {dtc['weekday_count']} giao dịch, TB {format_currency_vn(dtc['weekday_daily_avg'])}/ngày)"
            )
        elif metrics.get("goals") and (norm_query.advisor_intent == "goal" or "periods_summary" not in metrics):
            scope_label = norm_query.temporal_scopes[0].label if norm_query.temporal_scopes else ""
            base_m = (
                metrics["periods_summary"][0]
                if metrics.get("periods_summary")
                else metrics
            )
            tot_inc = float(base_m.get("total_income", 0.0) or 0.0)
            tot_exp = float(base_m.get("total_expense", 0.0) or 0.0)
            net_sav = float(base_m.get("net_savings", tot_inc - tot_exp) or 0.0)
            if scope_label:
                lines.append(f"- Thời gian: {scope_label}")
            lines.append(
                f"- Thu nhập: {format_currency_vn(tot_inc)} | Chi tiêu: {format_currency_vn(tot_exp)} | "
                f"{'Thặng dư' if net_sav >= 0 else 'Thâm hụt'}: {format_currency_vn(abs(net_sav))}"
            )
            lines.append("- Đánh giá mục tiêu:")
            for ge in metrics["goals"][:3]:
                if ge.get("months_at_current_pace") is not None:
                    est_part = (
                        f" (dự kiến Tháng {ge['estimated_completion_month']})"
                        if ge.get("estimated_completion_month")
                        else ""
                    )
                    status_txt = f"dự kiến cần {ge['months_at_current_pace']} tháng{est_part}"
                else:
                    deficit = float(
                        ge.get("break_even_monthly_gap")
                        or max(0.0, -float(ge.get("current_monthly_surplus", 0.0)))
                    )
                    status_txt = (
                        f"hiện đang thâm hụt {format_currency_vn(deficit)}/tháng, "
                        f"cần tăng thu hoặc giảm chi ít nhất {format_currency_vn(deficit)}/tháng để hòa vốn trước khi tích lũy"
                    )
                lines.append(
                    f"  + {ge['name']}: Mục tiêu {format_currency_vn(ge['target_amount'])} "
                    f"(cần {format_currency_vn(ge['monthly_required'])}/tháng, "
                    f"thiếu {format_currency_vn(ge['monthly_gap'])}/tháng) — {status_txt}."
                )
        elif "periods_summary" in metrics:
            for item in metrics["periods_summary"]:
                lines.append(
                    f"- {item['label']}: Tổng chi tiêu {format_currency_vn(item['total_expense'])} "
                    f"({item['transaction_count']} giao dịch)"
                )
            lines.append(
                f"- Chênh lệch: {format_currency_vn(metrics['difference_amount'])} "
                f"({metrics.get('percentage_change', 0.0):+.2f}%)"
            )
            if metrics.get("root_cause_drivers"):
                lines.append("- Nguyên nhân biến động chính:")
                for d in metrics["root_cause_drivers"][:3]:
                    delta_fmt = f"{d['delta']:+,.0f}".replace(",", ".")
                    lines.append(
                        f"  + {d['merchant']}: {format_currency_vn(d['current_amount'])} vs "
                        f"{format_currency_vn(d['previous_amount'])} ({delta_fmt} VNĐ)"
                    )
        else:
            scope_label = norm_query.temporal_scopes[0].label if norm_query.temporal_scopes else ""
            lines.append(f"- Thời gian: {scope_label}")
            exp_cnt = int(metrics.get("expense_transaction_count", metrics.get("transaction_count", 0)))
            inc_cnt = int(metrics.get("income_transaction_count", 0))
            tot_cnt = int(metrics.get("total_transaction_count", exp_cnt + inc_cnt))
            if norm_query.is_list_query and (norm_query.include_all_types or inc_cnt > 0):
                lines.append(
                    f"- Tổng số giao dịch: {tot_cnt} giao dịch ({exp_cnt} chi tiêu, {inc_cnt} thu nhập)"
                )
            lines.append(
                f"- Tổng chi tiêu: {format_currency_vn(metrics.get('total_expense', 0.0))} "
                f"({exp_cnt} giao dịch chi tiêu)"
            )
            if metrics.get("total_income", 0.0) > 0:
                lines.append(
                    f"- Tổng thu nhập: {format_currency_vn(metrics['total_income'])} | "
                    f"Tiết kiệm: {format_currency_vn(metrics.get('net_savings', 0.0))} "
                    f"({metrics.get('savings_rate_pct', 0.0):.2f}%)"
                )

        if evidence:
            if norm_query.is_list_query:
                if len(evidence) > 50:
                    total_matched = int(metrics.get("total_matched_transactions", len(evidence)))
                    table_md = BudgetRAGEngine._build_transaction_list_markdown(
                        evidence,
                        total_matched=total_matched,
                        is_english=_is_english_query(norm_query.original_query),
                    )
                    if table_md:
                        lines.append(f"\n{table_md}")
                else:
                    lines.append(f"\nDanh sách đầy đủ {len(evidence)} giao dịch:")
                    for idx, tx in enumerate(evidence, start=1):
                        kind_lbl = "Thu" if tx.is_income else "Chi"
                        sign = "+" if tx.is_income else "-"
                        lines.append(
                            f"- {idx}. [{tx.date.strftime('%d/%m/%Y')}] ({kind_lbl}) {tx.category}: "
                            f"{tx.description or tx.category} — {sign}{format_currency_vn(tx.amount)}"
                        )
            else:
                lines.append("\nCác giao dịch dẫn chứng tiêu biểu:")
                for tx in evidence[:5]:
                    lines.append(
                        f"- [{tx.date.strftime('%d/%m/%Y')}] {tx.category}: "
                        f"{tx.description or tx.category} — {format_currency_vn(tx.amount)}"
                    )

        return "\n".join(lines)

    def ask(
        self,
        user_id: str,
        question: str,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> BudgetResponse:
        """
        Executes the full RAG pipeline:
        Multi-turn Rewrite -> Normalization -> Dual-Level Hybrid Retrieval -> LLM Generation -> Verification Gate.
        """
        planner_active = LLMQueryPlanner.can_plan(self.llm)
        base_norm = MultiTurnQueryRewriter.rewrite_and_normalize(
            question,
            self.normalizer,
            history=history,
            llm=None if planner_active else self.llm,
        )
        if planner_active:
            norm_query = LLMQueryPlanner.plan(
                question,
                base_norm,
                normalizer=self.normalizer,
                llm=self.llm,
                history=history,
            )
        else:
            norm_query = base_norm

        def _retrieve_context() -> Tuple[str, Dict[str, Any], List[Transaction]]:
            if norm_query.is_comparative and len(norm_query.temporal_scopes) >= 2:
                return self._build_comparative_context(user_id, norm_query, history=history)
            return self._build_standard_context(user_id, norm_query, history=history)

        try:
            context_str, metrics, evidence = _retrieve_context()
        except VectorDimensionMismatchError:
            logger.warning(
                "Auto-reindexing user '%s' after ChromaDB embedding dimension switch.",
                user_id,
            )
            self.reindex_user(user_id)
            context_str, metrics, evidence = _retrieve_context()

        system_prompt = (
            "Bạn là BudgetBot - trợ lý điều tra & đối thoại tài chính cá nhân thông minh và trung thực. "
            "Nhiệm vụ của bạn là trả lời các câu hỏi chuyên sâu về chi tiêu, thương hiệu, nguyên nhân biến động, "
            "thói quen cuối tuần/ngày thường, mục tiêu tiết kiệm và kịch bản What-if của người dùng một cách ngắn gọn, rõ ràng. "
            "Trả lời cùng ngôn ngữ với câu hỏi của người dùng (tiếng Việt nếu hỏi tiếng Việt, tiếng Anh nếu hỏi tiếng Anh). "
            "QUY TẮC CỐT LÕI:\n"
            "1. Dựa HOÀN TOÀN vào phần 'SỐ LIỆU ĐỐI CHIẾU XÁC THỰC' và các mục dữ liệu được cung cấp.\n"
            "2. Tuyệt đối KHÔNG tự ý bịa đặt, phỏng đoán, làm tròn sai lệch bất kỳ con số nào, và KHÔNG tự đưa ra ví dụ/kịch bản giả định với con số mới (như tự chọn mức chi tiêu giả định) nếu con số đó không có trong phần SỐ LIỆU ĐỐI CHIẾU XÁC THỰC.\n"
            "3. Nếu context không có thông tin, hãy thông báo rõ ràng là chưa ghi nhận giao dịch khớp điều kiện.\n"
            "4. Khi trả lời câu hỏi 'Tại sao?' hoặc 'What-if', hãy nêu rõ thương hiệu/khoản chi cụ thể và con số tác động thực tế.\n"
            "5. Nếu có sự khác biệt giữa 'SỐ LIỆU ĐỐI CHIẾU XÁC THỰC' và 'TÓM TẮT TỪ VECTOR STORE', LUÔN TUYỆT ĐỐI tin theo 'SỐ LIỆU ĐỐI CHIẾU XÁC THỰC' và 'DANH SÁCH GIAO DỊCH XÁC THỰC TỪ CƠ SỞ DỮ LIỆU'. Khi người dùng hỏi số lượng hoặc liệt kê giao dịch, hãy nêu chính xác tổng số giao dịch (gồm cả chi tiêu và thu nhập nếu có), giữ đầy đủ danh sách đã cung cấp (nếu ≤ 50 giao dịch); nếu có > 50 giao dịch thì chỉ viết phần tổng kết ngắn gọn vì hệ thống sẽ tự động nối bảng đầy đủ ngay phía dưới, không tự liệt kê lẻ từng dòng và không bao giờ tự bịa thêm giao dịch.\n"
            "6. Khi nêu thứ trong tuần hoặc phân nhóm Ngày thường (Thứ Hai–Thứ Sáu) và Cuối tuần (Thứ Bảy–Chủ Nhật), BẮT BUỘC giữ nguyên chính xác nhãn thứ và phân nhóm đã tính sẵn trong danh sách SQL, TUYỆT ĐỐI không tự tính nhẩm lại lịch."
        )

        history_block = ""
        if history:
            recent = history[-6:]
            formatted_turns = [
                f"- {turn.get('role', 'user')}: {turn.get('content', '')}"
                for turn in recent
                if turn.get("content")
            ]
            if formatted_turns:
                history_block = "LỊCH SỬ HỘI THOẠI GẦN ĐÂY:\n" + "\n".join(formatted_turns) + "\n\n"

        rewritten_line = (
            f"NGỮ CẢNH TRUY VẤN ĐÃ MỞ RỘNG: {norm_query.rewritten_query}\n\n"
            if norm_query.rewritten_query
            else ""
        )
        lang_instruction = (
            "\n\n(Language requirement: Respond strictly in English.)"
            if _is_english_query(question)
            else ""
        )
        user_prompt = (
            f"{history_block}"
            f"CÂU HỎI CỦA NGƯỜI DÙNG: {question}\n"
            f"{rewritten_line}\n"
            f"THÔNG TIN VÀ SỐ LIỆU XÁC THỰC:\n{context_str}{lang_instruction}\n\n"
            "Hãy trả lời câu hỏi:"
        )

        draft_answer = ""
        verification_passed = False
        faithfulness = 1.0
        discrepancies: List[str] = []
        status = "passed"
        attempt = 0
        rejected_draft: Optional[str] = None

        llm_error_fallback_msg: Optional[str] = None
        for attempt in range(2):
            try:
                draft_answer = self.llm.generate(user_prompt, system_prompt)
            except ProviderError as exc:
                if attempt == 0 and not self.fallback_on_llm_error:
                    raise
                logger.warning(
                    "LLM invocation failed on attempt %d (%s); falling back to deterministic verified summary.",
                    attempt + 1,
                    exc,
                )
                if attempt == 0:
                    llm_error_fallback_msg = str(exc)
                verification_passed = False
                break

            if not draft_answer or not draft_answer.strip():
                verification_passed = False
                faithfulness = 0.0
                discrepancies = ["Mô hình không trả về nội dung văn bản."]
                user_prompt += (
                    "\n\n[CẢNH BÁO TỪ HỆ THỐNG]: Câu trả lời vừa rồi bị trống. "
                    "Hãy viết câu trả lời trực tiếp, ngắn gọn bằng văn bản dựa trên SỐ LIỆU ĐỐI CHIẾU XÁC THỰC."
                )
                continue

            verification_passed, faithfulness, discrepancies = FaithfulnessVerifier.verify(
                draft_answer, metrics, evidence, context_text=context_str
            )

            if verification_passed:
                status = "passed" if attempt == 0 else "corrected"
                break

            user_prompt += (
                f"\n\n[CẢNH BÁO TỪ HỆ THỐNG XÁC THỰC]: Câu trả lời của bạn chứa các con số chưa được xác thực: {discrepancies}. "
                "Hãy viết lại câu trả lời, bỏ mọi con số/kịch bản giả định tự nghĩ ra và CHỈ sử dụng chính xác các con số trong phần SỐ LIỆU ĐỐI CHIẾU XÁC THỰC."
            )

        used_deterministic_fallback = False
        draft_faithfulness: Optional[float] = None
        if not verification_passed or not draft_answer.strip():
            # ADR 0010 Step 4: Replace hallucinated or empty draft with verified deterministic summary
            status = "failed"
            rejected_draft = draft_answer.strip()
            draft_faithfulness = faithfulness
            faithfulness = 1.0
            used_deterministic_fallback = True
            draft_answer = self._build_deterministic_fallback_answer(norm_query, metrics, evidence)

        if not used_deterministic_fallback and norm_query.is_list_query and not norm_query.top_n and len(evidence) > 50:
            full_table_md = self._build_transaction_list_markdown(
                evidence,
                total_matched=int(metrics.get("total_matched_transactions", len(evidence))),
                is_english=_is_english_query(question),
            )
            if full_table_md:
                draft_answer = f"{draft_answer.rstrip()}\n\n{full_table_md}"

        summary_cards, suggested_actions, follow_up_suggestions = self._build_structured_ui_payloads(
            norm_query, metrics, evidence
        )

        trace: Dict[str, Any] = {
            "query_intent": norm_query.intent,
            "is_comparative": norm_query.is_comparative,
            "temporal_scopes": [s.model_dump(mode="json") for s in norm_query.temporal_scopes],
            "target_categories": norm_query.target_categories,
            "excluded_categories": norm_query.excluded_categories,
            "search_keywords": norm_query.search_keywords,
            "excluded_keywords": norm_query.excluded_keywords,
            "transaction_type": norm_query.transaction_type,
            "group_by": norm_query.group_by,
            "planner_used": norm_query.planner_used,
            "semantic_concepts": norm_query.semantic_concepts,
            "use_keyword_filter": norm_query.use_keyword_filter,
            "min_amount": norm_query.min_amount,
            "max_amount": norm_query.max_amount,
            "top_n": norm_query.top_n,
            "day_type": norm_query.day_type,
            "advisor_intent": norm_query.advisor_intent,
            "is_why_query": norm_query.is_why_query,
            "rewritten_query": norm_query.rewritten_query,
            "discrepancies_detected": discrepancies,
            "verification_attempts": attempt + 1,
            "mock_llm": self.is_using_mock_llm,
            "llm_framework": (
                "langchain"
                if isinstance(self.llm, LangChainLLMProvider)
                else ("mock" if self.is_using_mock_llm else type(self.llm).__name__)
            ),
        }
        if rejected_draft is not None:
            trace["rejected_draft"] = rejected_draft
        if draft_faithfulness is not None:
            trace["draft_faithfulness_score"] = draft_faithfulness
        if llm_error_fallback_msg is not None:
            trace["llm_error_fallback"] = llm_error_fallback_msg

        return BudgetResponse(
            answer=draft_answer.strip(),
            evidence_transactions=evidence,
            metrics=metrics,
            verification_status=status,  # type: ignore
            faithfulness_score=faithfulness,
            execution_trace=trace,
            summary_cards=summary_cards,
            suggested_actions=suggested_actions,
            follow_up_suggestions=follow_up_suggestions,
        )
