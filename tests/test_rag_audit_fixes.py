"""Regression & audit verification tests for RAG listing/counting, NVIDIA NIM resilience,
timezone normalization, dirty ChromaDB sync, verification counts, and auth isolation.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient
import pytest

from pfm_rag.adapters.db import SQLiteDatabaseAdapter
from pfm_rag.adapters.providers import (
    LangChainLLMProvider,
    LLMProvider,
    MockEmbeddingProvider,
    MockLLMProvider,
    OpenAILLMProvider,
    ProviderError,
)
from pfm_rag.adapters.vector import ChromaVectorAdapter
from pfm_rag.engine import BudgetRAGEngine
from pfm_rag.normalizer import VietnameseNormalizer
from pfm_rag.schema import Transaction
from pfm_rag.time_utils import get_app_timezone, now_local_aware
from pfm_rag.verification import FaithfulnessVerifier
from src.adapters.userstore import SQLiteUserStore
from src.rag.db_adapter import BudgetBotDatabaseAdapter
from src.rag.service import BudgetBotRAGService


class _CapturingLLM(LLMProvider):
    def __init__(self, reply: str = ""):
        self.reply = reply
        self.last_prompt: str = ""
        self.last_system_prompt: str = ""

    def generate(self, prompt: str, system_prompt=None) -> str:
        self.last_prompt = prompt
        self.last_system_prompt = system_prompt or ""
        return self.reply


def _make_engine(llm: LLMProvider | None = None, ref: datetime | None = None, fallback_on_llm_error: bool = False):
    emb = MockEmbeddingProvider()
    vec = ChromaVectorAdapter(
        embedding_provider=emb,
        collection_name=f"audit_test_{id(emb)}",
    )
    return BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(":memory:"),
        vector_adapter=vec,
        llm_provider=llm or MockLLMProvider(),
        embedding_provider=emb,
        normalizer=VietnameseNormalizer(reference_time=ref or datetime(2026, 12, 23), taxonomy="budgetbot"),
        fallback_on_llm_error=fallback_on_llm_error,
    )


def test_danh_sach_does_not_match_shopping_and_supports_unaccented_vn():
    norm = VietnameseNormalizer(reference_time=datetime(2026, 12, 23), taxonomy="budgetbot")

    n1 = norm.normalize("danh sách giao dịch tháng này")
    assert n1.target_categories == []
    assert n1.is_list_query is True
    assert n1.include_all_types is True
    assert n1.intent == "metric_lookup"
    assert n1.temporal_scopes[0].period_key == "2026-12"

    n2 = norm.normalize("so giao dich co trong thang")
    assert n2.is_list_query is True
    assert n2.include_all_types is True
    assert n2.intent == "metric_lookup"
    assert n2.temporal_scopes[0].period_key == "2026-12"

    n3 = norm.normalize("thang truoc chi tieu bao nhieu")
    assert n3.temporal_scopes[0].period_key == "2026-11"
    assert n3.has_explicit_temporal_scope is True

    n4 = norm.normalize("thang 5/2026 mua sam bao nhieu")
    assert n4.temporal_scopes[0].period_key == "2026-05"
    assert "Shopping" in n4.target_categories

    n5 = norm.normalize("liet ke tat ca giao dich trong thang")
    assert n5.is_list_query is True
    assert n5.include_all_types is True
    assert n5.intent == "metric_lookup"


def test_list_and_count_return_all_expenses_and_income_100_percent():
    llm = _CapturingLLM("Trong tháng 12/2026, bạn có 15 giao dịch (12 chi tiêu, 3 thu nhập) với tổng chi tiêu 1.200.000 VNĐ.")
    engine = _make_engine(llm=llm)
    uid = "u_list_all"

    txs = []
    for i in range(12):
        txs.append(
            Transaction(
                id=f"exp_{i}",
                user_id=uid,
                date=datetime(2026, 12, i + 1, 10, 0),
                amount=100_000.0,
                category="Food" if i % 2 == 0 else "Transport",
                description=f"Khoản chi số {i + 1}",
                is_income=False,
            )
        )
    for j in range(3):
        txs.append(
            Transaction(
                id=f"inc_{j}",
                user_id=uid,
                date=datetime(2026, 12, j + 15, 9, 0),
                amount=1_000_000.0,
                category="Income",
                description=f"Khoản thu số {j + 1}",
                is_income=True,
            )
        )
    engine.sync_transactions(uid, txs)

    for q in (
        "số giao dịch có trong tháng",
        "danh sách giao dịch tháng này",
        "liệt kê tất cả giao dịch trong tháng",
    ):
        resp = engine.ask(uid, q)
        assert resp.metrics["total_transaction_count"] == 15
        assert resp.metrics["expense_transaction_count"] == 12
        assert resp.metrics["income_transaction_count"] == 3
        assert resp.metrics["transaction_count"] == 12  # backward-compatible expense count
        assert len(resp.evidence_transactions) == 15
        # SQL list is directly injected into the LLM prompt (not just top-3 vector highlights)
        assert "Khoản chi số 1" in llm.last_prompt
        assert "Khoản chi số 12" in llm.last_prompt
        assert "Khoản thu số 3" in llm.last_prompt
        assert "CÁC TÓM TẮT TRÍCH XUẤT TỪ VECTOR STORE" not in llm.last_prompt


def test_empty_month_and_large_120_txn_month_edge_cases():
    llm = _CapturingLLM("")
    engine = _make_engine(llm=llm)
    uid = "u_edges"

    # Seed 120 transactions in 2026-10 (exceeds >50 display threshold)
    txs = [
        Transaction(
            id=f"tx_{i}",
            user_id=uid,
            date=datetime(2026, 10, (i % 28) + 1, 12, 0),
            amount=50_000.0,
            category="Food" if i % 3 == 0 else ("Transport" if i % 3 == 1 else "Shopping"),
            description=f"Giao dịch {i + 1}",
            is_income=False,
        )
        for i in range(120)
    ]
    engine.sync_transactions(uid, txs)

    # Empty month (2026-09)
    r_empty = engine.ask(uid, "danh sách giao dịch tháng 09/2026")
    assert r_empty.metrics["total_transaction_count"] == 0
    assert r_empty.evidence_transactions == []
    assert "2026-10" in llm.last_prompt
    assert "Không có giao dịch nào trong kỳ này." in llm.last_prompt

    # Large month (120 transactions)
    r_big = engine.ask(uid, "liệt kê tất cả giao dịch tháng 10/2026")
    assert r_big.metrics["total_transaction_count"] == 120
    assert r_big.metrics["displayed_in_reply_count"] == 120
    assert len(r_big.evidence_transactions) == 120
    assert "120 giao dịch khớp yêu cầu" in llm.last_prompt
    assert "Tổng hợp số lượng giao dịch chi theo danh mục:" in llm.last_prompt
    assert "### Danh sách đầy đủ 120 giao dịch" in r_big.answer
    assert "| 120 |" in r_big.answer


def test_faithfulness_verifier_catches_small_transaction_count_hallucination():
    metrics = {
        "transaction_count": 41,
        "expense_transaction_count": 41,
        "income_transaction_count": 6,
        "total_transaction_count": 47,
        "total_expense": 2_710_000.0,
    }
    passed_bad, _, disc_bad = FaithfulnessVerifier.verify(
        "Trong tháng này bạn chỉ có 3 giao dịch.", metrics, []
    )
    assert passed_bad is False
    assert disc_bad

    passed_good, score_good, disc_good = FaithfulnessVerifier.verify(
        "Trong tháng này bạn có 47 giao dịch (41 giao dịch chi tiêu, 6 giao dịch thu nhập) với tổng chi 2.710.000 VNĐ.",
        metrics,
        [],
    )
    assert passed_good is True
    assert score_good == 1.0
    assert disc_good == []


def test_unclosed_think_tag_is_stripped():
    raw = "<think>Let me count all 47 transactions carefully"
    assert OpenAILLMProvider._clean_output(raw) == ""

    mixed = "Kết quả: 47 giao dịch.<think>internal reasoning truncated"
    assert OpenAILLMProvider._clean_output(mixed) == "Kết quả: 47 giao dịch."


def test_langchain_provider_410_failover_and_transient_retry():
    class _FakeStatusError(RuntimeError):
        def __init__(self, code: int, msg: str):
            super().__init__(msg)
            self.status_code = code

    # 1. HTTP 410 Gone -> fails over to fallback_models automatically
    provider = LangChainLLMProvider(
        provider="langchain",
        api_key="test-key",
        model="retired-model",
        base_url="https://integrate.api.nvidia.com/v1",
        fallback_models=["qwen/qwen4-35b-a3b"],
        max_retries=0,
    )
    calls = []

    def fake_build(target_model: str):
        return f"fake_model:{target_model}"

    def fake_invoke(chain, payload):
        calls.append(provider.active_model)
        if provider.active_model == "retired-model":
            raise _FakeStatusError(410, "Error code: 410")
        return "OK from fallback"

    provider._build_openai_chat_model = fake_build
    provider._build_chains = lambda cm: setattr(provider, "_raw_chain_user_only", cm) or setattr(provider, "_raw_chain_with_system", cm)
    provider._invoke_text = fake_invoke

    out = provider.generate("hello")
    assert out == "OK from fallback"
    assert provider.active_model == "qwen/qwen4-35b-a3b"
    assert calls == ["retired-model", "qwen/qwen4-35b-a3b"]

    # 2. HTTP 429 transient error -> retries with backoff and succeeds
    provider2 = LangChainLLMProvider(
        provider="langchain",
        api_key="test-key",
        model="qwen/qwen4-35b-a3b",
        base_url="https://integrate.api.nvidia.com/v1",
        max_retries=2,
    )
    attempts = {"n": 0}

    def flaky_invoke(chain, payload):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise _FakeStatusError(429, "Error code: 429 rate limit")
        return "OK after retry"

    provider2._invoke_text = flaky_invoke
    with patch("pfm_rag.adapters.providers.time.sleep") as mock_sleep:
        out2 = provider2.generate("hello")
    assert out2 == "OK after retry"
    assert attempts["n"] == 2
    mock_sleep.assert_called_once()


def test_llm_error_fallback_returns_verified_sql_summary():
    class _DownLLM(LLMProvider):
        def generate(self, prompt: str, system_prompt=None) -> str:
            raise ProviderError("NVIDIA NIM timeout")

    engine = _make_engine(llm=_DownLLM(), fallback_on_llm_error=True)
    uid = "u_down"
    engine.sync_transactions(
        uid,
        [
            Transaction(
                id="t1",
                user_id=uid,
                date=datetime(2026, 12, 5, 10, 0),
                amount=150_000.0,
                category="Food",
                description="Phở bò",
                is_income=False,
            )
        ],
    )
    resp = engine.ask(uid, "số giao dịch có trong tháng")
    assert resp.verification_status == "failed"
    assert resp.execution_trace.get("llm_error_fallback") == "NVIDIA NIM timeout"
    assert "150.000 VNĐ" in resp.answer
    assert "1 giao dịch" in resp.answer


def test_dirty_sync_orphan_cleanup_and_null_amount_safety(tmp_path):
    store = SQLiteUserStore(str(tmp_path / "dirty.db"))
    try:
        uid = "u_dirty"
        store.add_transaction(uid, {"date": "2026-12-01", "description": "Pho", "amount": -50_000.0, "category": "Food"})
        store.add_transaction(uid, {"date": "2026-11-01", "description": "Cafe", "amount": -35_000.0, "category": "Food"})

        # Null amount safety
        mapped = BudgetBotDatabaseAdapter.row_to_transaction(
            uid, {"id": "null_amt", "date": "2026-12-02", "description": "Null row", "amount": None, "category": "Other"}
        )
        assert mapped.amount == 0.0

        svc = BudgetBotRAGService(store, chroma_dir=":memory:", allow_mock=True)
        svc.ensure_user_indexed(uid)
        assert svc.engine.vector_store.has_user_chunks(uid) is True
        assert svc.engine.vector_store.has_user_tx_chunks(uid) is True

        # Delete all 2026-11 rows -> 2026-11 chunks must be completely gone
        nov_txs = store.list_transactions(uid, month="2026-11")
        for t in nov_txs:
            store.delete_transaction(uid, t["id"])
            svc.sync_after_delete(uid, t)
        nov_chunks = svc.engine.vector_store.collection.get(
            where={"$and": [{"user_id": uid}, {"period": "2026-11"}]}, include=[]
        )
        assert nov_chunks["ids"] == []

        # Simulate dirty sync failure -> next ensure_user_indexed repairs it
        svc._dirty_users.add(uid)
        svc.ensure_user_indexed(uid)
        assert uid not in svc._dirty_users
    finally:
        store.close()


def test_x_user_id_blocked_when_insecure_flag_disabled(monkeypatch):
    from dataclasses import replace
    from src import auth
    from src.app import app

    monkeypatch.setenv("ALLOW_INSECURE_X_USER_ID", "false")
    monkeypatch.setattr(auth, "config", replace(auth.config, allow_insecure_x_user_id=False))
    client = TestClient(app)
    res = client.get("/transactions", headers={"X-User-Id": "victim-user-id"})
    assert res.status_code == 401


def test_upload_status_enforces_user_isolation():
    from src import handlers

    handlers._store_local_job("JOB#iso_test", {"job_id": "JOB#iso_test", "user_id": "owner_A", "status": "COMPLETED"})
    assert handlers.handle_upload_status("owner_A", "JOB#iso_test", None)["status"] == "COMPLETED"
    assert handlers.handle_upload_status("attacker_B", "JOB#iso_test", None)["status"] == "NOT_FOUND"


def test_app_timezone_defaults_to_utc_plus_7():
    tz = get_app_timezone()
    now_dt = now_local_aware()
    assert now_dt.tzinfo is not None
    assert now_dt.utcoffset() == timedelta(hours=7)
    assert tz is not None


def test_english_list_queries_and_language_detection():
    from pfm_rag.engine import _is_english_query

    norm = VietnameseNormalizer(reference_time=datetime(2026, 12, 23), taxonomy="budgetbot")
    for q in (
        "list all transaction category food in december",
        "show all food transactions in december",
        "list food transactions",
    ):
        nq = norm.normalize(q)
        assert nq.is_list_query is True, f"Expected is_list_query=True for {q!r}"
        assert nq.intent == "metric_lookup", f"Expected metric_lookup for {q!r}, got {nq.intent}"
        assert nq.target_categories == ["Food"], f"Expected ['Food'] for {q!r}, got {nq.target_categories}"
        assert _is_english_query(q) is True, f"Expected English detection for {q!r}"


def test_offline_category_negation_filters_out_excluded_category():
    llm = _CapturingLLM("")
    engine = _make_engine(llm=llm)
    uid = "u_neg"
    engine.sync_transactions(
        uid,
        [
            Transaction(id="f1", user_id=uid, date=datetime(2026, 11, 2), amount=50_000, category="Food", description="Phở", is_income=False),
            Transaction(id="f2", user_id=uid, date=datetime(2026, 11, 5), amount=30_000, category="Food", description="Bún bò", is_income=False),
            Transaction(id="s1", user_id=uid, date=datetime(2026, 11, 7), amount=100_000, category="Shopping", description="Áo thun", is_income=False),
            Transaction(id="t1", user_id=uid, date=datetime(2026, 11, 9), amount=200_000, category="Transfer", description="Trả nợ", is_income=False),
            Transaction(id="i1", user_id=uid, date=datetime(2026, 11, 10), amount=10_000_000, category="Income", description="Lương", is_income=True),
        ],
    )

    q = "bạn có thể liệt kê cho tôi tất cả các giao dịch ko nằm trong mục ăn uống của tháng 11"
    resp = engine.ask(uid, q)
    assert resp.execution_trace["target_categories"] == []
    assert resp.execution_trace["excluded_categories"] == ["Food"]
    assert all(tx.category != "Food" for tx in resp.evidence_transactions)
    assert {tx.id for tx in resp.evidence_transactions} == {"s1", "t1", "i1"}
    assert resp.metrics["total_transaction_count"] == 3
    assert resp.metrics["expense_transaction_count"] == 2
    assert resp.metrics["income_transaction_count"] == 1
    assert "Áo thun" in llm.last_prompt
    assert "Trả nợ" in llm.last_prompt
    assert "Lương" in llm.last_prompt
    assert "Phở" not in llm.last_prompt


def test_llm_query_planner_negation_custom_range_groupby_weekdays_and_fallback():
    class _FakePlannerLLM(LLMProvider):
        def __init__(self, plan_dict=None, fail_plan: bool = False):
            self.plan_dict = plan_dict or {}
            self.fail_plan = fail_plan
            self.last_prompt = ""

        def generate_json(self, prompt: str, system_prompt=None, schema=None):
            if self.fail_plan:
                raise ProviderError("Planner JSON failed")
            if schema is not None:
                return schema.model_validate(self.plan_dict).model_dump()
            return self.plan_dict

        def generate(self, prompt: str, system_prompt=None) -> str:
            self.last_prompt = prompt
            return ""

    # 1. Exclusion + list query
    planner_neg = _FakePlannerLLM(
        {
            "periods": [{"start_date": "2026-11-01", "end_date": "2026-11-30"}],
            "intent": "metric_lookup",
            "include_categories": [],
            "exclude_categories": ["Food"],
            "transaction_type": "all",
            "is_list_query": True,
        }
    )
    engine = _make_engine(llm=planner_neg)
    uid = "u_plan"
    engine.sync_transactions(
        uid,
        [
            Transaction(id="n_food", user_id=uid, date=datetime(2026, 11, 2), amount=45_000, category="Food", description="Cà phê", is_income=False),
            Transaction(id="n_food2", user_id=uid, date=datetime(2026, 11, 9), amount=80_000, category="Food", description="Cơm tấm", is_income=False),  # Monday
            Transaction(id="n_food3", user_id=uid, date=datetime(2026, 11, 10), amount=25_000, category="Food", description="Bánh mì", is_income=False),  # Tuesday
            Transaction(id="n_ent", user_id=uid, date=datetime(2026, 11, 12), amount=150_000, category="Entertainment", description="Xem phim", is_income=False),
            Transaction(id="m_oct", user_id=uid, date=datetime(2026, 10, 5), amount=900_000, category="Shopping", description="Mua giày", is_income=False),
        ],
    )
    r_neg = engine.ask(uid, "show everything except food in nov")
    assert r_neg.execution_trace["planner_used"] is True
    assert r_neg.execution_trace["excluded_categories"] == ["Food"]
    assert {t.id for t in r_neg.evidence_transactions} == {"n_ent"}

    # 2. Custom range + include Food + exclude keyword 'cà phê' + min_amount 30k + Monday only (weekday=0)
    engine.llm = _FakePlannerLLM(
        {
            "periods": [{"start_date": "2026-11-01", "end_date": "2026-11-15"}],
            "intent": "metric_lookup",
            "include_categories": ["Food"],
            "exclude_keywords": ["cà phê"],
            "min_amount": 30000,
            "weekdays": [0],
            "transaction_type": "expense",
            "is_list_query": True,
        }
    )
    r_custom = engine.ask(uid, "liệt kê ăn uống thứ 2 từ 1/11 đến 15/11 trên 30k trừ cà phê")
    assert [t.id for t in r_custom.evidence_transactions] == ["n_food2"]

    # 3. group_by=month across 2026
    engine.llm = _FakePlannerLLM(
        {
            "periods": [{"start_date": "2026-01-01", "end_date": "2026-12-31"}],
            "intent": "metric_lookup",
            "transaction_type": "expense",
            "group_by": "month",
        }
    )
    r_grp = engine.ask(uid, "tháng nào năm 2026 chi nhiều nhất?")
    assert r_grp.metrics["grouped_breakdown"][0]["key"] == "2026-10"
    assert r_grp.metrics["grouped_breakdown"][0]["total_expense"] == 900_000.0

    # 4. Graceful fallback to rule-based normalizer if generate_json raises ProviderError
    engine.llm = _FakePlannerLLM(fail_plan=True)
    r_fb = engine.ask(uid, "giao dịch không nằm trong ăn uống tháng 11")
    assert r_fb.execution_trace["planner_used"] is False
    assert r_fb.execution_trace["excluded_categories"] == ["Food"]


def test_verifier_extracts_vietnamese_shorthand_variants():
    sample = "Bạn đã chi 20k, 20.000đ, 20,000 VND, 1.5tr, 1tr5, 20 ngàn, 1.2M và 2 triệu rưỡi."
    extracted = FaithfulnessVerifier._extract_numbers(sample)
    expected = [20000.0, 20000.0, 20000.0, 1500000.0, 1500000.0, 20000.0, 1200000.0, 2500000.0]
    assert sorted(extracted) == sorted(expected)

    # Hallucinated shorthand figures must be caught by Verification Gate
    passed, score, discrepancies = FaithfulnessVerifier.verify(
        "Tổng chi là 1tr5 và phí 20 ngàn, tương đương 1.2M",
        {"total_expense": 500000.0},
        [],
    )
    assert passed is False
    assert score == 0.0
    assert len(discrepancies) == 3

    # Grounded shorthand figures must pass
    passed_ok, score_ok, disc_ok = FaithfulnessVerifier.verify(
        "Bạn đã chi 1tr5",
        {"total_expense": 1500000.0},
        [],
    )
    assert passed_ok is True
    assert score_ok == 1.0
    assert disc_ok == []

    passed_m, score_m, disc_m = FaithfulnessVerifier.verify(
        "Tổng chi là 1.5M",
        {"total_expense": 1500000.0},
        [],
    )
    assert passed_m is True
    assert score_m == 1.0
    assert disc_m == []



