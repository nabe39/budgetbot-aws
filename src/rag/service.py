"""BudgetBot RAG Service orchestrating pfm_rag inside the BudgetBot FastAPI backend."""

from __future__ import annotations

from collections import defaultdict
import json
import logging
import os
import re
import threading
from typing import Any, Dict, List, Literal, Optional, Set, Tuple

from pydantic import BaseModel, Field, field_validator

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
from pfm_rag.adapters.vector import ChromaVectorAdapter
from pfm_rag.aggregator import AggregationEngine, format_currency_vn
from pfm_rag.engine import BudgetRAGEngine
from pfm_rag.normalizer import VietnameseNormalizer

from src import advisor
from src.adapters import caps as caps_store
from src.adapters import goals as goals_store
from src.adapters.statement_parser import parse_vietnamese_amount
from src.config import config
from src.rag.db_adapter import BudgetBotDatabaseAdapter, canonicalize_category, parse_txn_date

logger = logging.getLogger(__name__)


class CoachInsightModel(BaseModel):
    title: str
    description: str
    type: Literal["positive", "warning", "neutral"] = "neutral"
    actionable_steps: List[str] = Field(default_factory=list)

    @field_validator("type", mode="before")
    @classmethod
    def _normalize_type(cls, v: Any) -> str:
        val = str(v or "").strip().lower()
        return val if val in ("positive", "warning", "neutral") else "neutral"

    @field_validator("actionable_steps", mode="before")
    @classmethod
    def _normalize_steps(cls, v: Any) -> List[str]:
        if isinstance(v, str):
            return [v] if v.strip() else []
        if isinstance(v, list):
            return [str(item) for item in v if str(item).strip()]
        return []


class SuggestedCapModel(BaseModel):
    category: str
    suggested_cap: float
    reason: str = ""

    @field_validator("category", mode="before")
    @classmethod
    def _normalize_category(cls, v: Any) -> str:
        return canonicalize_category(str(v or ""))

    @field_validator("suggested_cap", mode="before")
    @classmethod
    def _normalize_cap_amount(cls, v: Any) -> float:
        if isinstance(v, str):
            parsed = parse_vietnamese_amount(v)
            return abs(float(parsed)) if parsed is not None else 0.0
        return float(v)


class CoachOutputModel(BaseModel):
    insights: List[CoachInsightModel]
    suggested_caps: List[SuggestedCapModel] = Field(default_factory=list)


class BudgetBotRAGService:
    """
    Facade connecting BudgetBot's FastAPI routes, userstore, and budget_caps
    with pfm_rag's Dual-Path RAG engine and incremental ChromaDB index.
    """

    def __init__(
        self,
        userstore: Any,
        engine: Optional[BudgetRAGEngine] = None,
        chroma_dir: Optional[str] = None,
        allow_mock: Optional[bool] = None,
    ):
        self.userstore = userstore
        self.db_adapter = BudgetBotDatabaseAdapter(userstore)
        self._index_lock = threading.RLock()
        self._dirty_users: Set[str] = set()

        resolved_chroma_dir = config.rag_chroma_dir if chroma_dir is None else chroma_dir
        resolved_allow_mock = config.rag_allow_mock if allow_mock is None else allow_mock
        self.chroma_dir = resolved_chroma_dir

        if engine is not None:
            self.engine = engine
            return

        emb_provider = self._build_embedding_provider(resolved_allow_mock)
        llm_provider = self._build_llm_provider(resolved_allow_mock)

        persist_dir = (
            resolved_chroma_dir
            if resolved_chroma_dir and resolved_chroma_dir.strip() != ":memory:"
            else None
        )
        collection_name = (
            "budgetbot_pfm_chunks"
            if persist_dir
            else f"budgetbot_pfm_mem_{id(self)}"
        )
        vector_adapter = ChromaVectorAdapter(
            embedding_provider=emb_provider,
            collection_name=collection_name,
            persist_directory=persist_dir,
        )
        normalizer = VietnameseNormalizer(taxonomy="budgetbot")

        self.engine = BudgetRAGEngine(
            db_adapter=self.db_adapter,
            vector_adapter=vector_adapter,
            llm_provider=llm_provider,
            embedding_provider=emb_provider,
            normalizer=normalizer,
            allow_mock_fallback=resolved_allow_mock,
            fallback_on_llm_error=bool(getattr(config, "rag_llm_error_fallback", False)),
            budget_caps_provider=self._safe_get_caps,
            advisor_context_provider=self._safe_get_advisor_context,
        )

    @staticmethod
    def _build_embedding_provider(allow_mock: bool) -> EmbeddingProvider:
        emb_backend = (config.rag_embedding_provider or "").strip().lower()
        emb_base_url = (config.rag_embedding_base_url or "").strip()
        emb_api_key = (config.rag_embedding_api_key or os.getenv("OPENAI_API_KEY") or "").strip()
        emb_model = (config.rag_embedding_model or "").strip() or None
        emb_device = (config.rag_embedding_device or "").strip() or None

        parsed_timeout: Optional[float] = None
        raw_emb_timeout = (getattr(config, "rag_embedding_timeout", "") or "").strip()
        if raw_emb_timeout:
            try:
                val = float(raw_emb_timeout)
                if val > 0:
                    parsed_timeout = val
            except ValueError:
                pass

        parsed_batch_size: Optional[int] = None
        raw_emb_batch = (getattr(config, "rag_embedding_batch_size", "") or "").strip()
        if raw_emb_batch:
            try:
                val = int(raw_emb_batch)
                if val > 0:
                    parsed_batch_size = val
            except ValueError:
                pass

        if emb_backend == "local":
            return SentenceTransformerEmbeddingProvider(
                model_name=emb_model or SentenceTransformerEmbeddingProvider.DEFAULT_MODEL,
                device=emb_device,
            )
        if emb_base_url or emb_api_key:
            return OpenAIEmbeddingProvider(
                api_key=emb_api_key or None,
                model=emb_model,
                base_url=emb_base_url or None,
                timeout=parsed_timeout,
                batch_size=parsed_batch_size,
            )
        if allow_mock:
            return MockEmbeddingProvider()
        raise ValueError(
            "Embedding backend not configured. Set PFM_RAG_EMBEDDING_BASE_URL, OPENAI_API_KEY, "
            "or PFM_RAG_EMBEDDING_PROVIDER=local."
        )

    @staticmethod
    def _build_llm_provider(allow_mock: bool) -> LLMProvider:
        provider_cfg = (config.rag_llm_provider or "").strip().lower()
        llm_base_url = (config.rag_llm_base_url or "").strip()
        llm_api_key = (config.rag_llm_api_key or os.getenv("OPENAI_API_KEY") or "").strip()
        llm_model = (config.rag_llm_model or "").strip() or None
        gemini_key = (config.gemini_api_key or "").strip()
        ollama_url = (config.ollama_base_url or "").strip()

        parsed_max_tokens: Optional[int] = None
        raw_max_tokens = (getattr(config, "rag_llm_max_tokens", "") or "").strip()
        if raw_max_tokens:
            try:
                val = int(raw_max_tokens)
                if val > 0:
                    parsed_max_tokens = val
            except ValueError:
                pass

        parsed_enable_thinking: Optional[bool] = None
        raw_thinking = (getattr(config, "rag_llm_enable_thinking", "") or "").strip().lower()
        if raw_thinking in ("0", "false", "no"):
            parsed_enable_thinking = False
        elif raw_thinking in ("1", "true", "yes"):
            parsed_enable_thinking = True

        parsed_max_retries: Optional[int] = None
        raw_max_retries = (getattr(config, "rag_llm_max_retries", "") or "").strip()
        if raw_max_retries:
            try:
                parsed_max_retries = max(0, int(raw_max_retries))
            except ValueError:
                pass

        raw_fallbacks = (getattr(config, "rag_llm_fallback_models", "") or "").strip()
        parsed_fallbacks = [m.strip() for m in raw_fallbacks.split(",") if m.strip()] if raw_fallbacks else None

        lc_kwargs: Dict[str, Any] = {
            "timeout": float(getattr(config, "rag_llm_timeout", 120.0) or 120.0),
            "streaming": bool(getattr(config, "rag_llm_streaming", True)),
            "max_tokens": parsed_max_tokens,
            "enable_thinking": parsed_enable_thinking,
            "max_retries": parsed_max_retries,
            "fallback_models": parsed_fallbacks,
        }

        if provider_cfg == "openai_raw" and (llm_base_url or llm_api_key):
            return OpenAILLMProvider(
                api_key=llm_api_key or None,
                model=llm_model,
                base_url=llm_base_url or None,
            )
        if provider_cfg in ("gemini", "google") or (
            not provider_cfg and not llm_base_url and not llm_api_key and gemini_key
        ):
            return LangChainLLMProvider.from_config(
                provider="gemini",
                api_key=llm_api_key or gemini_key or None,
                model=llm_model,
                **lc_kwargs,
            )
        if provider_cfg == "ollama" or (
            not provider_cfg and not llm_base_url and not llm_api_key and ollama_url
        ):
            return LangChainLLMProvider.from_config(
                provider="ollama",
                model=llm_model,
                base_url=llm_base_url or ollama_url or None,
                **lc_kwargs,
            )
        if llm_base_url or llm_api_key:
            return LangChainLLMProvider.from_config(
                provider=provider_cfg or "langchain",
                api_key=llm_api_key or None,
                model=llm_model,
                base_url=llm_base_url or None,
                **lc_kwargs,
            )
        if allow_mock:
            return MockLLMProvider()
        raise ValueError(
            "LLM backend not configured. Set PFM_RAG_LLM_BASE_URL, OPENAI_API_KEY, "
            "GEMINI_API_KEY, or PFM_RAG_LLM_PROVIDER."
        )

    @staticmethod
    def _safe_get_caps(user_id: str) -> Dict[str, float]:
        try:
            return caps_store.get_caps(user_id) or {}
        except Exception as exc:
            logger.debug("Could not load budget caps for user '%s': %s", user_id, exc)
            return {}

    def _safe_get_advisor_context(
        self,
        user_id: str,
        month: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Loads deterministic forecast, recurring leaks, anomalies, and saved goals for RAG."""
        forecast: Dict[str, Any] = {}
        goals: List[Dict[str, Any]] = []
        try:
            caps = self._safe_get_caps(user_id)
            forecast = advisor.build_forecast(
                user_id=user_id,
                userstore=self.userstore,
                caps=caps,
                month=month,
            ) or {}
        except Exception as exc:
            logger.debug("Could not load advisor forecast for user '%s': %s", user_id, exc)
        try:
            goals = goals_store.list_goals(user_id) or []
        except Exception as exc:
            logger.debug("Could not load savings goals for user '%s': %s", user_id, exc)
        return {"forecast": forecast, "goals": goals}

    def _safe_upsert_tx_chunks(self, user_id: str, txns: List[Dict[str, Any]]) -> None:
        if not txns:
            return
        try:
            mapped = [self.db_adapter.row_to_transaction(user_id, t) for t in txns if t]
            if not mapped:
                return
            chunks = AggregationEngine.generate_transaction_chunks(user_id, mapped)
            with self._index_lock:
                self.engine.vector_store.upsert_transaction_chunks(user_id, chunks)
        except Exception as exc:
            with self._index_lock:
                self._dirty_users.add(user_id)
            logger.warning("Non-fatal tx chunk upsert skipped for user '%s' (marked dirty): %s", user_id, exc)

    def _safe_delete_tx_chunk(self, user_id: str, txn: Optional[Dict[str, Any]]) -> None:
        if not txn or txn.get("id") is None:
            return
        try:
            with self._index_lock:
                self.engine.vector_store.delete_transaction_chunk(user_id, str(txn["id"]))
        except Exception as exc:
            with self._index_lock:
                self._dirty_users.add(user_id)
            logger.warning("Non-fatal tx chunk delete skipped for user '%s' (marked dirty): %s", user_id, exc)

    @staticmethod
    def _extract_period_and_category(txn: Optional[Dict[str, Any]]) -> Optional[Tuple[str, Optional[str]]]:
        if not txn:
            return None
        dt = parse_txn_date(txn.get("date") or txn.get("txn_date"))
        period = dt.strftime("%Y-%m")
        raw_amount = float(txn.get("amount", 0.0))
        cat = canonicalize_category(txn.get("category"))
        is_income = (cat == "Income") or (raw_amount > 0)
        return period, (None if is_income else cat)

    def ensure_user_indexed(self, user_id: str) -> None:
        """Lazily backfills or repairs ChromaDB chunks for users with missing/dirty index state."""
        with self._index_lock:
            is_dirty = user_id in self._dirty_users
            has_chunks = self.engine.vector_store.has_user_chunks(user_id)
            has_tx_chunks = (
                self.engine.vector_store.has_user_tx_chunks(user_id)
                if hasattr(self.engine.vector_store, "has_user_tx_chunks")
                else True
            )
            if is_dirty or not has_chunks or not has_tx_chunks:
                txs = self.db_adapter.get_transactions(user_id)
                if txs or is_dirty:
                    try:
                        self.engine.reindex_user(user_id)
                        self._dirty_users.discard(user_id)
                    except (ProviderError, TimeoutError) as exc:
                        self._dirty_users.add(user_id)
                        logger.warning(
                            "Non-fatal lazy RAG backfill skipped for user '%s' (remains dirty): %s",
                            user_id,
                            exc,
                        )

    def sync_after_create(self, user_id: str, txn: Optional[Dict[str, Any]]) -> None:
        info = self._extract_period_and_category(txn)
        if not info:
            return
        period, exp_cat = info
        touched: Set[str] = {exp_cat} if exp_cat else set()
        if self._safe_sync_periods(user_id, {period: touched}) and txn:
            self._safe_upsert_tx_chunks(user_id, [txn])

    def sync_after_batch(self, user_id: str, txns: List[Dict[str, Any]]) -> None:
        if not txns:
            return
        touched_by_period: Dict[str, Set[str]] = defaultdict(set)
        for txn in txns:
            info = self._extract_period_and_category(txn)
            if not info:
                continue
            period, exp_cat = info
            touched_by_period.setdefault(period, set())
            if exp_cat:
                touched_by_period[period].add(exp_cat)
        if touched_by_period and self._safe_sync_periods(user_id, touched_by_period):
            self._safe_upsert_tx_chunks(user_id, txns)

    def sync_after_update(
        self,
        user_id: str,
        before_txn: Optional[Dict[str, Any]],
        after_txn: Optional[Dict[str, Any]],
    ) -> None:
        touched_by_period: Dict[str, Set[str]] = defaultdict(set)
        for item in (before_txn, after_txn):
            info = self._extract_period_and_category(item)
            if not info:
                continue
            period, exp_cat = info
            touched_by_period.setdefault(period, set())
            if exp_cat:
                touched_by_period[period].add(exp_cat)
        if touched_by_period and self._safe_sync_periods(user_id, touched_by_period) and after_txn:
            self._safe_upsert_tx_chunks(user_id, [after_txn])

    def sync_after_delete(self, user_id: str, before_txn: Optional[Dict[str, Any]]) -> None:
        info = self._extract_period_and_category(before_txn)
        if not info:
            return
        period, exp_cat = info
        touched: Set[str] = {exp_cat} if exp_cat else set()
        self._safe_sync_periods(user_id, {period: touched})
        self._safe_delete_tx_chunk(user_id, before_txn)

    def _safe_sync_periods(self, user_id: str, touched_by_period: Dict[str, Set[str]]) -> bool:
        """
        Incrementally re-indexes touched periods. Returns True if callers should also
        incrementally upsert transaction chunks (False when full reindex_user already
        indexed all transaction chunks, or when an indexing error occurred).
        """
        try:
            with self._index_lock:
                if not self.engine.vector_store.has_user_chunks(user_id):
                    # First-time index: capture any pre-existing seeded rows alongside new mutations
                    self.engine.reindex_user(user_id)
                    return False
                for period in sorted(touched_by_period.keys()):
                    self.engine.reindex_period(
                        user_id,
                        period,
                        touched_categories=touched_by_period[period],
                    )
                return True
        except Exception as exc:
            with self._index_lock:
                self._dirty_users.add(user_id)
            logger.warning("Non-fatal RAG incremental sync failure for user '%s' (marked dirty): %s", user_id, exc)
            return False

    def reindex_user(self, user_id: str) -> int:
        with self._index_lock:
            count = self.engine.reindex_user(user_id)
            self._dirty_users.discard(user_id)
            return count

    def chat(
        self,
        user_id: str,
        message: str,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, Any]:
        self.ensure_user_indexed(user_id)
        resp = self.engine.ask(user_id, message, history=history)

        serialized_evidence = [
            {
                "id": t.id,
                "date": t.date.strftime("%Y-%m-%d"),
                "description": t.description,
                "amount": t.amount if t.is_income else -t.amount,
                "category": t.category,
                "is_income": t.is_income,
                "confidence": t.metadata.get("confidence", "high"),
            }
            for t in resp.evidence_transactions
        ]

        return {
            "reply": resp.answer,
            "evidence_transactions": serialized_evidence,
            "metrics": resp.metrics,
            "verification_status": resp.verification_status,
            "faithfulness_score": resp.faithfulness_score,
            "execution_trace": resp.execution_trace,
            "summary_cards": resp.summary_cards,
            "suggested_actions": resp.suggested_actions,
            "follow_up_suggestions": resp.follow_up_suggestions,
        }

    def get_dynamic_suggestions(self, user_id: str, lang: str = "vi") -> List[Dict[str, Any]]:
        """
        Generates 4 data-driven investigative prompts based on the user's real recurring leaks,
        at-risk budget caps, recent anomalies, and saved goals (with smart investigative fallbacks).
        """
        is_en = str(lang or "vi").strip().lower().startswith("en")
        ctx = self._safe_get_advisor_context(user_id)
        forecast = ctx.get("forecast") or {}
        goals = ctx.get("goals") or []
        leaks = forecast.get("recurring_leaks") or []
        anomalies = forecast.get("anomalies") or []
        at_risk_caps = [
            c
            for c in (forecast.get("cap_forecasts") or [])
            if c.get("status") in ("exceeded", "at_risk", "warning")
        ]

        suggestions: List[Dict[str, Any]] = []
        seen: Set[str] = set()

        def _add(text: str, tag: str) -> None:
            clean = text.strip()
            if clean and clean not in seen and len(suggestions) < 4:
                seen.add(clean)
                suggestions.append({"text": clean, "tag": tag})

        # 1. Top recurring leak -> What-if or merchant drilldown
        if leaks:
            top_leak = leaks[0]
            pat = str(top_leak.get("pattern") or "").strip()
            if pat:
                short_pat = pat[:24].strip()
                if is_en:
                    _add(f"If I cut 50% of '{short_pat}'?", "leak")
                else:
                    _add(f"Nếu cắt 50% '{short_pat}' dư thêm bao nhiêu?", "leak")

        # 2. At-risk cap or recent anomaly -> Root-cause 'Why?'
        if at_risk_caps:
            risky = at_risk_caps[0]
            cat = str(risky.get("category") or "")
            if cat:
                if is_en:
                    _add(f"Why is {cat} up this month?", "cap")
                else:
                    _add(f"Tại sao {cat} tháng này tăng?", "cap")
        elif anomalies:
            anom = anomalies[0]
            desc = str(anom.get("description") or "")
            cat = str(anom.get("category") or "")
            if desc:
                if is_en:
                    _add(f"Why the {cat} spike this month?", "anomaly")
                else:
                    _add(f"Tại sao {cat} có khoản đột biến?", "anomaly")

        # 3. Saved savings goal -> Pace feasibility check
        if goals:
            g0 = goals[0]
            g_name = str(g0.get("name") or "").strip()
            if g_name:
                short_goal = g_name[:24].strip()
                if is_en:
                    _add(f"On track for '{short_goal}' goal?", "goal")
                else:
                    _add(f"Có kịp đạt mục tiêu {short_goal}?", "goal")

        # 4. Fill remaining slots with high-value investigative prompts (never duplicates of Overview/Coach)
        fallbacks = (
            [
                ("Top 5 expenses this quarter", "top_n"),
                ("Weekend vs weekday spending?", "habit"),
                ("Coffee / milk tea (last 3 months)", "semantic"),
                ("Food over 500k last week?", "filter"),
            ]
            if is_en
            else [
                ("Top 5 khoản chi lớn nhất quý này", "top_n"),
                ("Cuối tuần hay ngày thường chi nhiều hơn?", "habit"),
                ("3 tháng gần đây chi cà phê / trà sữa?", "semantic"),
                ("Tuần rồi có khoản Ăn uống trên 500k?", "filter"),
            ]
        )
        for text, tag in fallbacks:
            if len(suggestions) >= 4:
                break
            _add(text, tag)

        return suggestions

    def get_anomalies(self, user_id: str, period: Optional[str] = None) -> List[Dict[str, Any]]:
        reports = self.engine.detect_anomalies(user_id, period=period)
        return [
            {
                "transaction_id": r.transaction.id,
                "date": r.transaction.date.strftime("%Y-%m-%d"),
                "description": r.transaction.description,
                "category": r.transaction.category,
                "amount": r.transaction.amount if r.transaction.is_income else -r.transaction.amount,
                "category_mean": r.category_mean,
                "category_std": r.category_std,
                "z_score": r.z_score,
                "message": r.message,
            }
            for r in reports
        ]

    def generate_coach_insights(
        self,
        user_id: str,
        curr_totals: Dict[str, float],
        prev_totals: Dict[str, float],
        current_month_str: str,
        prev_month_str: str,
        lang: str = "vi",
        curr_income: Optional[float] = None,
        forecast: Optional[Dict[str, Any]] = None,
        goals: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        is_en = str(lang or "vi").strip().lower().startswith("en")
        anomalies = self.get_anomalies(user_id, period=current_month_str)
        active_caps = self._safe_get_caps(user_id)

        if forecast is None or goals is None:
            ctx = self._safe_get_advisor_context(user_id, month=current_month_str)
            if forecast is None:
                forecast = ctx.get("forecast") or {}
            if goals is None:
                goals = ctx.get("goals") or []

        eff_income = (
            float(curr_income)
            if curr_income is not None
            else float((forecast or {}).get("current_income", 0.0) or 0.0)
        )
        proj_expense = float((forecast or {}).get("projected_expense", 0.0) or 0.0)
        proj_net = float((forecast or {}).get("projected_net", eff_income - proj_expense) or 0.0)
        cap_risks = [
            c for c in ((forecast or {}).get("cap_forecasts") or [])
            if c.get("status") in ("exceeded", "at_risk", "warning")
        ]
        recurring_leaks = ((forecast or {}).get("recurring_leaks") or [])[:3]
        active_goals = (goals or [])[:3]

        if not self.engine.is_using_mock_llm:
            anomaly_lines: List[str] = []
            seen_anom_descs: Set[str] = set()
            for a in anomalies[:3]:
                msg = str(a.get("message") or "").strip()
                if msg and msg not in seen_anom_descs:
                    anomaly_lines.append(msg)
                    seen_anom_descs.add(msg)
            for a in ((forecast or {}).get("anomalies") or [])[:3]:
                desc = str(a.get("description") or "").strip()
                cat = str(a.get("category") or "").strip()
                amt = float(a.get("amount", 0.0) or 0.0)
                line = f"{desc} ({cat}: {format_currency_vn(amt)})" if desc else ""
                if line and not any(desc.lower() in existing.lower() for existing in anomaly_lines):
                    anomaly_lines.append(line)

            prompt = (
                "Analyze the user's financial data and return personalized insights and budget cap suggestions.\n"
                f"Previous Month ({prev_month_str}) Expenses (VND): {json.dumps(prev_totals, ensure_ascii=False)}\n"
                f"Current Month ({current_month_str}) Income (VND): {round(eff_income, 2)}\n"
                f"Current Month ({current_month_str}) Expenses (VND): {json.dumps(curr_totals, ensure_ascii=False)}\n"
                f"Projected End-of-Month Expense (VND): {round(proj_expense, 2)}, Projected Net (VND): {round(proj_net, 2)}\n"
                f"Active Budget Caps (VND): {json.dumps(active_caps, ensure_ascii=False)}\n"
                f"At-Risk/Exceeded Caps: {json.dumps(cap_risks, ensure_ascii=False)}\n"
                f"Recurring Spending Leaks: {json.dumps(recurring_leaks, ensure_ascii=False)}\n"
                f"Active Savings Goals: {json.dumps(active_goals, ensure_ascii=False)}\n"
                f"Statistical Anomalies (excluding Transfer): {json.dumps(anomaly_lines, ensure_ascii=False)}\n\n"
                "Guidelines:\n"
                "- Reference the user's actual income, projected end-of-month surplus/deficit, recurring leaks, or savings goals when relevant.\n"
                "- Do NOT suggest a new budget cap for a category already listed in Active Budget Caps unless raising/lowering it is clearly justified.\n\n"
                "Respond STRICTLY with raw JSON (no markdown code fences, no prose). Schema:\n"
                "{\n"
                '  "insights": [\n'
                '    {"title": "...", "description": "...", "type": "positive|warning|neutral", "actionable_steps": ["..."]}\n'
                "  ],\n"
                '  "suggested_caps": [\n'
                '    {"category": "Food|Transport|...", "suggested_cap": 2000000, "reason": "..."}\n'
                "  ]\n"
                "}"
            )
            system_lang = (
                "Use English for all user-facing strings while keeping category keys in PascalCase."
                if is_en
                else "Use Vietnamese for user-facing strings while keeping category keys in PascalCase."
            )
            system_prompt = (
                "You are BudgetBot Financial Coach. Output ONLY valid JSON matching the exact schema. "
                f"{system_lang}"
            )
            try:
                if isinstance(self.engine.llm, LangChainLLMProvider):
                    parsed = self.engine.llm.generate_json(
                        prompt,
                        system_prompt,
                        schema=CoachOutputModel,
                    )
                else:
                    raw_reply = self.engine.llm.generate(prompt, system_prompt)
                    parsed = self._parse_coach_json(raw_reply)
                if parsed is not None:
                    return {
                        "insights": parsed["insights"],
                        "suggested_caps": parsed["suggested_caps"],
                        "anomalies": anomalies,
                    }
            except Exception as exc:
                logger.warning("Live coach LLM generation failed, falling back to deterministic insights: %s", exc)

        return self._build_deterministic_coach(
            curr_totals=curr_totals,
            prev_totals=prev_totals,
            current_month_str=current_month_str,
            prev_month_str=prev_month_str,
            anomalies=anomalies,
            active_caps=active_caps,
            lang=lang,
            curr_income=eff_income,
            forecast=forecast,
            goals=active_goals,
        )

    @staticmethod
    def _parse_coach_json(raw_reply: str) -> Optional[Dict[str, Any]]:
        text = (raw_reply or "").strip()
        if "```" in text:
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()
        start_idx = text.find("{")
        end_idx = text.rfind("}")
        if start_idx == -1 or end_idx == -1 or end_idx <= start_idx:
            return None
        try:
            obj = json.loads(text[start_idx : end_idx + 1])
        except json.JSONDecodeError:
            return None
        insights = obj.get("insights")
        suggested_caps = obj.get("suggested_caps")
        if not isinstance(insights, list):
            return None
        if not isinstance(suggested_caps, list):
            suggested_caps = []
        return {"insights": insights, "suggested_caps": suggested_caps}

    @staticmethod
    def _build_deterministic_coach(
        curr_totals: Dict[str, float],
        prev_totals: Dict[str, float],
        current_month_str: str,
        prev_month_str: str,
        anomalies: List[Dict[str, Any]],
        active_caps: Dict[str, float],
        lang: str = "vi",
        curr_income: Optional[float] = None,
        forecast: Optional[Dict[str, Any]] = None,
        goals: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        is_en = str(lang or "vi").strip().lower().startswith("en")
        insights: List[Dict[str, Any]] = []
        suggested_caps: List[Dict[str, Any]] = []

        curr_sum = sum(curr_totals.values())
        prev_sum = sum(prev_totals.values())
        eff_income = (
            float(curr_income)
            if curr_income is not None
            else float((forecast or {}).get("current_income", 0.0) or 0.0)
        )
        proj_expense = float((forecast or {}).get("projected_expense", curr_sum) or 0.0)
        proj_net = float((forecast or {}).get("projected_net", eff_income - proj_expense) or 0.0)
        recurring_leaks = (forecast or {}).get("recurring_leaks") or []

        if eff_income > 0 and proj_net < 0:
            if is_en:
                insights.append(
                    {
                        "title": "Month-end deficit warning",
                        "description": (
                            f"Projected spending reaches {format_currency_vn(proj_expense)}, "
                            f"exceeding your {format_currency_vn(eff_income)} income by {format_currency_vn(abs(proj_net))}."
                        ),
                        "type": "warning",
                        "actionable_steps": [
                            "Trim non-essential spending for the rest of the month to avoid a deficit."
                        ],
                    }
                )
            else:
                insights.append(
                    {
                        "title": "Cảnh báo thâm hụt cuối tháng",
                        "description": (
                            f"Chi tiêu dự kiến cuối tháng đạt {format_currency_vn(proj_expense)}, "
                            f"vượt thu nhập {format_currency_vn(eff_income)} khoảng {format_currency_vn(abs(proj_net))}."
                        ),
                        "type": "warning",
                        "actionable_steps": [
                            "Cắt giảm các khoản chi không thiết yếu trong phần còn lại của tháng để tránh thâm hụt."
                        ],
                    }
                )

        if curr_totals:
            top_cat, top_val = max(curr_totals.items(), key=lambda x: x[1])
            if is_en:
                insights.append(
                    {
                        "title": f"Top spending category: {top_cat}",
                        "description": (
                            f"In {current_month_str}, you spent the most on {top_cat} "
                            f"({format_currency_vn(top_val)} out of {format_currency_vn(curr_sum)} total spending)."
                        ),
                        "type": "neutral",
                        "actionable_steps": [
                            f"Review your {top_cat} transactions to optimize the largest expenses."
                        ],
                    }
                )
            else:
                insights.append(
                    {
                        "title": f"Danh mục chi lớn nhất: {top_cat}",
                        "description": (
                            f"Trong tháng {current_month_str}, bạn chi nhiều nhất cho {top_cat} "
                            f"({format_currency_vn(top_val)} trên tổng chi {format_currency_vn(curr_sum)})."
                        ),
                        "type": "neutral",
                        "actionable_steps": [
                            f"Rà soát các giao dịch thuộc nhóm {top_cat} để tối ưu khoản chi lớn."
                        ],
                    }
                )
        else:
            if is_en:
                insights.append(
                    {
                        "title": "No spending recorded this month",
                        "description": f"No expenses have been recorded yet in {current_month_str}.",
                        "type": "positive",
                        "actionable_steps": ["Upload a statement or log transactions so AI can analyze them."],
                    }
                )
            else:
                insights.append(
                    {
                        "title": "Chưa có dữ liệu chi tiêu tháng này",
                        "description": f"Chưa ghi nhận khoản chi nào trong tháng {current_month_str}.",
                        "type": "positive",
                        "actionable_steps": ["Tải lên sao kê hoặc ghi chép giao dịch để AI phân tích."],
                    }
                )

        if prev_sum > 0 and curr_sum > 0:
            diff = curr_sum - prev_sum
            pct = (diff / prev_sum) * 100.0
            if diff > 0:
                if is_en:
                    insights.append(
                        {
                            "title": "Spending increased vs. last month",
                            "description": (
                                f"Total spending in {current_month_str} rose by {format_currency_vn(diff)} "
                                f"(+{pct:.1f}%) compared to {prev_month_str}."
                            ),
                            "type": "warning",
                            "actionable_steps": ["Set a monthly budget cap for the fastest-growing category."],
                        }
                    )
                else:
                    insights.append(
                        {
                            "title": "Chi tiêu tăng so với tháng trước",
                            "description": (
                                f"Tổng chi tháng {current_month_str} tăng {format_currency_vn(diff)} "
                                f"(+{pct:.1f}%) so với tháng {prev_month_str}."
                            ),
                            "type": "warning",
                            "actionable_steps": ["Thiết lập hạn mức chi tiêu cho nhóm tăng mạnh."],
                        }
                    )
            else:
                if is_en:
                    insights.append(
                        {
                            "title": "Strong spending discipline",
                            "description": (
                                f"You reduced spending by {format_currency_vn(abs(diff))} ({pct:.1f}%) "
                                f"compared to {prev_month_str}."
                            ),
                            "type": "positive",
                            "actionable_steps": ["Keep up your current spending pace."],
                        }
                    )
                else:
                    insights.append(
                        {
                            "title": "Kiểm soát chi tiêu hiệu quả",
                            "description": (
                                f"Bạn đã giảm {format_currency_vn(abs(diff))} ({pct:.1f}%) "
                                f"so với tháng {prev_month_str}."
                            ),
                            "type": "positive",
                            "actionable_steps": ["Duy trì kỷ luật chi tiêu hiện tại."],
                        }
                    )

        if anomalies:
            top_anom = anomalies[0]
            if is_en:
                anom_desc = (
                    f"'{top_anom['description']}' ({format_currency_vn(abs(float(top_anom['amount'])))} on "
                    f"{top_anom['date']}) is well above your {top_anom['category']} average "
                    f"({format_currency_vn(float(top_anom['category_mean']))})."
                )
                insights.append(
                    {
                        "title": "Unusual spending spike detected",
                        "description": anom_desc,
                        "type": "warning",
                        "actionable_steps": ["Check whether this was a one-off purchase or a recurring expense."],
                    }
                )
            else:
                insights.append(
                    {
                        "title": "Phát hiện khoản chi bất thường",
                        "description": top_anom["message"],
                        "type": "warning",
                        "actionable_steps": ["Kiểm tra lại xem đây là chi tiêu phát sinh một lần hay định kỳ."],
                    }
                )

        if recurring_leaks:
            top_leak = recurring_leaks[0]
            leak_pat = str(top_leak.get("pattern") or "")
            leak_cnt = int(top_leak.get("count") or 0)
            leak_tot = float(top_leak.get("total_amount") or 0.0)
            leak_ann = float(top_leak.get("annualized_impact") or leak_tot * 12)
            if is_en:
                insights.append(
                    {
                        "title": f"Recurring leak detected: {leak_pat}",
                        "description": (
                            f"You spent {leak_cnt} times this month totaling {format_currency_vn(leak_tot)} "
                            f"(~{format_currency_vn(leak_ann)}/year)."
                        ),
                        "type": "neutral",
                        "actionable_steps": [f"Review '{leak_pat}' frequency and aim to cut 20–30%."],
                    }
                )
            else:
                insights.append(
                    {
                        "title": f"Phát hiện khoản chi lặp lại: {leak_pat}",
                        "description": (
                            f"Bạn đã chi {leak_cnt} lần trong tháng này với tổng {format_currency_vn(leak_tot)} "
                            f"(~{format_currency_vn(leak_ann)}/năm)."
                        ),
                        "type": "neutral",
                        "actionable_steps": [f"Rà soát lại tần suất chi cho '{leak_pat}' để cắt giảm 20–30%."],
                    }
                )

        for cat, amt in sorted(curr_totals.items(), key=lambda x: x[1], reverse=True):
            if cat in active_caps and amt > active_caps[cat]:
                if is_en:
                    insights.append(
                        {
                            "title": f"{cat} budget cap exceeded",
                            "description": (
                                f"You have spent {format_currency_vn(amt)}, exceeding your "
                                f"{format_currency_vn(active_caps[cat])} budget cap."
                            ),
                            "type": "warning",
                            "actionable_steps": [f"Pause non-essential {cat} spending for the rest of the month."],
                        }
                    )
                else:
                    insights.append(
                        {
                            "title": f"Vượt hạn mức {cat}",
                            "description": (
                                f"Bạn đã chi {format_currency_vn(amt)}, vượt hạn mức "
                                f"{format_currency_vn(active_caps[cat])} đã đặt."
                            ),
                            "type": "warning",
                            "actionable_steps": [f"Tạm dừng chi tiêu không thiết yếu cho {cat} trong phần còn lại của tháng."],
                        }
                    )
            elif cat not in active_caps and amt > 0 and len(suggested_caps) < 3:
                rec_cap = int(round(amt * 0.9 / 50000.0) * 50000) or int(amt)
                reason = (
                    f"Current spending is {format_currency_vn(amt)}; setting a {format_currency_vn(rec_cap)} cap targets 10% savings."
                    if is_en
                    else f"Chi tiêu hiện tại là {format_currency_vn(amt)}; đặt hạn mức {format_currency_vn(rec_cap)} giúp tiết kiệm 10%."
                )
                suggested_caps.append(
                    {
                        "category": cat,
                        "suggested_cap": rec_cap,
                        "reason": reason,
                    }
                )

        return {
            "insights": insights[:5],
            "suggested_caps": suggested_caps,
            "anomalies": anomalies,
        }

    def health_info(self) -> Dict[str, Any]:
        if isinstance(self.engine.embedding_provider, SentenceTransformerEmbeddingProvider):
            emb_mode = "local"
        elif self.engine.is_using_mock_embeddings:
            emb_mode = "mock"
        else:
            emb_mode = "live"

        if isinstance(self.engine.llm, LangChainLLMProvider):
            llm_framework = "langchain"
            llm_provider = getattr(self.engine.llm, "provider_name", "langchain")
        elif self.engine.is_using_mock_llm:
            llm_framework = "mock"
            llm_provider = "mock"
        else:
            llm_framework = "openai_sdk"
            llm_provider = "openai_compatible" if getattr(self.engine.llm, "base_url", None) else "openai"

        return {
            "enabled": True,
            "llm_mode": "mock" if self.engine.is_using_mock_llm else "live",
            "llm_framework": llm_framework,
            "llm_provider": llm_provider,
            "embedding_mode": emb_mode,
            "chroma_dir": self.chroma_dir,
        }
