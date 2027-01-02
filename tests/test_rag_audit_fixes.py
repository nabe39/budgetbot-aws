"""Regression & audit verification tests for RAG listing/counting, verification counts, and auth isolation."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from fastapi.testclient import TestClient

from pfm_rag.adapters.db import SQLiteDatabaseAdapter
from pfm_rag.adapters.providers import (
    LLMProvider,
    MockEmbeddingProvider,
    MockLLMProvider,
    OpenAILLMProvider,
)
from pfm_rag.adapters.vector import ChromaVectorAdapter
from pfm_rag.engine import BudgetRAGEngine
from pfm_rag.normalizer import VietnameseNormalizer
from pfm_rag.schema import Transaction
from pfm_rag.verification import FaithfulnessVerifier
from src import auth, handlers
from src.app import app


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


def test_x_user_id_blocked_when_insecure_flag_disabled(monkeypatch):
    monkeypatch.setenv("ALLOW_INSECURE_X_USER_ID", "false")
    monkeypatch.setattr(auth, "config", replace(auth.config, allow_insecure_x_user_id=False))
    client = TestClient(app)
    res = client.get("/transactions", headers={"X-User-Id": "victim-user-id"})
    assert res.status_code == 401


def test_upload_status_enforces_user_isolation():
    handlers._store_local_job("JOB#iso_test", {"job_id": "JOB#iso_test", "user_id": "owner_A", "status": "COMPLETED"})
    assert handlers.handle_upload_status("owner_A", "JOB#iso_test", None)["status"] == "COMPLETED"
    assert handlers.handle_upload_status("attacker_B", "JOB#iso_test", None)["status"] == "NOT_FOUND"
