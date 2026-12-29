"""
Unit and Integration Tests for pfm_rag Module.
Covers normalization, aggregation, anomaly detection, faithfulness verification,
multi-tenant isolation, incremental re-indexing, CSV import, and FastAPI endpoints.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
import sys
import tempfile
from typing import Optional

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from pfm_rag.adapters.db import SQLiteDatabaseAdapter
from pfm_rag.adapters.providers import LLMProvider, MockEmbeddingProvider, MockLLMProvider
from pfm_rag.adapters.vector import ChromaVectorAdapter
from pfm_rag.aggregator import AggregationEngine
from pfm_rag.anomaly import AnomalyDetector
from pfm_rag.engine import BudgetRAGEngine
from pfm_rag.ingestion.csv_importer import BankCSVImporter
from pfm_rag.normalizer import VietnameseNormalizer
from pfm_rag.schema import Transaction
from pfm_rag.verification import FaithfulnessVerifier


class _EchoLLM(LLMProvider):
    """Test helper that returns a predetermined string and records the last prompt."""

    def __init__(self, reply: str):
        self.reply = reply
        self.last_prompt: Optional[str] = None

    def generate(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        self.last_prompt = prompt
        return self.reply


def _make_isolated_engine(
    reference_time: Optional[datetime] = None,
    llm_provider: Optional[LLMProvider] = None,
    db_path: str = ":memory:",
    collection_suffix: str = "test",
) -> BudgetRAGEngine:
    emb = MockEmbeddingProvider()
    vec = ChromaVectorAdapter(
        embedding_provider=emb,
        collection_name=f"pfm_test_{collection_suffix}_{id(emb)}",
    )
    return BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(db_path=db_path),
        vector_adapter=vec,
        llm_provider=llm_provider or MockLLMProvider(),
        embedding_provider=emb,
        reference_time=reference_time,
    )


def test_vietnamese_normalizer_categories():
    normalizer = VietnameseNormalizer(reference_time=datetime(2026, 5, 20))
    q = "Tháng này tôi đi grab và ăn uống hết bao nhiêu tiền?"
    norm = normalizer.normalize(q)
    assert "Di chuyển" in norm.target_categories
    assert "Ăn uống" in norm.target_categories
    assert norm.intent == "metric_lookup"
    assert norm.temporal_scopes[0].period_key == "2026-05"


def test_vietnamese_normalizer_comparison():
    normalizer = VietnameseNormalizer(reference_time=datetime(2026, 5, 20))
    q = "So sánh chi tiêu tháng 5/2026 với tháng 4/2026"
    norm = normalizer.normalize(q)
    assert norm.is_comparative is True
    assert norm.intent == "comparison"
    period_keys = [s.period_key for s in norm.temporal_scopes]
    assert "2026-05" in period_keys
    assert "2026-04" in period_keys


def test_vietnamese_normalizer_dynamic_reference_time():
    normalizer = VietnameseNormalizer()
    t1 = normalizer.reference_time
    t2 = normalizer.reference_time
    assert t2 >= t1
    # Should reflect live clock rather than a hardcoded date
    assert abs((datetime.now() - t2).total_seconds()) < 5.0


def test_aggregation_engine():
    txs = [
        Transaction(id="1", user_id="u1", date=datetime(2026, 5, 2), amount=50000.0, category="Ăn uống", description="Bún bò"),
        Transaction(id="2", user_id="u1", date=datetime(2026, 5, 3), amount=150000.0, category="Ăn uống", description="Cơm niêu"),
    ]
    chunk = AggregationEngine.generate_category_chunk("u1", "2026-05", "Ăn uống", txs)
    assert chunk.metrics["total_amount"] == 200000.0
    assert chunk.metrics["transaction_count"] == 2
    assert chunk.metrics["average_amount"] == 100000.0
    assert chunk.metrics["max_amount"] == 150000.0
    assert "200.000 VNĐ" in chunk.text_content


def test_anomaly_detector():
    detector = AnomalyDetector(z_threshold=2.0)
    txs = [
        Transaction(id="1", user_id="u1", date=datetime(2026, 5, 1), amount=30000.0, category="Ăn uống", description="Bánh mì"),
        Transaction(id="2", user_id="u1", date=datetime(2026, 5, 2), amount=35000.0, category="Ăn uống", description="Cơm tấm"),
        Transaction(id="3", user_id="u1", date=datetime(2026, 5, 3), amount=40000.0, category="Ăn uống", description="Bún chả"),
        Transaction(id="4", user_id="u1", date=datetime(2026, 5, 4), amount=1500000.0, category="Ăn uống", description="Tiệc nhà hàng"),
    ]
    anomalies = detector.detect_anomalies(txs)
    assert len(anomalies) >= 1
    assert anomalies[0].transaction.amount == 1500000.0


def test_faithfulness_verifier():
    metrics = {
        "total_expense": 4250000.0,
        "transaction_count": 18,
        "difference_amount": -500000.0,
        "percentage_change": -12.5,
        "category_breakdown": {"Ăn uống": 4250000.0},
    }
    evidence = [
        Transaction(id="t1", user_id="u1", date=datetime(2026, 5, 15), amount=850000.0, category="Ăn uống", description="Hải sản")
    ]

    # Valid statement with dates, year 2026, comma/dot amounts, and negative delta magnitude
    answer_valid = (
        "Trong tháng 05/2026 (ngày 15/05/2026, năm 2026), bạn đã chi 4.250.000 VNĐ "
        "(hay 4,250,000 VNĐ), giảm 500.000 VNĐ (12.5%), khoản lớn nhất là 850.000 VNĐ."
    )
    passed, score, disc = FaithfulnessVerifier.verify(answer_valid, metrics, evidence)
    assert passed is True, f"Unexpected discrepancies: {disc}"
    assert score == 1.0

    # Hallucinated figure must fail
    answer_hallucinated = "Bạn đã chi 9.999.000 VNĐ cho ăn uống trong năm 2026."
    passed, score, disc = FaithfulnessVerifier.verify(answer_hallucinated, metrics, evidence)
    assert passed is False
    assert len(disc) == 1


def test_multi_tenant_isolation_and_metadata_persistence():
    with tempfile.TemporaryDirectory() as tmpdir:
        db_file = str(Path(tmpdir) / "pfm.db")
        engine = _make_isolated_engine(
            reference_time=datetime(2026, 5, 31),
            db_path=db_file,
            collection_suffix="tenant",
        )

        # Both users intentionally use the same transaction ID "tx_shared_1"
        engine.sync_transactions(
            "alice",
            [
                Transaction(
                    id="tx_shared_1",
                    user_id="alice",
                    date=datetime(2026, 5, 10),
                    amount=300000.0,
                    category="Ăn uống",
                    description="Alice lunch",
                    metadata={"source": "vcb", "tag": "work"},
                )
            ],
        )
        engine.sync_transactions(
            "bob",
            [
                Transaction(
                    id="tx_shared_1",
                    user_id="bob",
                    date=datetime(2026, 5, 10),
                    amount=900000.0,
                    category="Ăn uống",
                    description="Bob dinner",
                    metadata={"source": "momo"},
                )
            ],
        )

        alice_tx = engine.db.get_transaction("alice", "tx_shared_1")
        bob_tx = engine.db.get_transaction("bob", "tx_shared_1")
        assert alice_tx is not None and alice_tx.amount == 300000.0
        assert alice_tx.metadata == {"source": "vcb", "tag": "work"}
        assert bob_tx is not None and bob_tx.amount == 900000.0
        assert bob_tx.metadata == {"source": "momo"}

        # Vector queries must never leak across users
        alice_chunks = engine.vector_store.query("alice", "ăn uống", top_k=5)
        assert all(c.user_id == "alice" for c in alice_chunks)

        # Reject mismatched user_id payload
        try:
            engine.sync_transactions(
                "alice",
                [Transaction(id="bad", user_id="bob", date=datetime(2026, 5, 1), amount=100.0, category="Khác")],
            )
            assert False, "Expected ValueError on mismatched user_id"
        except ValueError:
            pass


def test_incremental_sync_preserves_full_month_chunks():
    engine = _make_isolated_engine(reference_time=datetime(2026, 5, 31), collection_suffix="inc")
    uid = "u_inc"

    # Batch 1
    engine.sync_transactions(
        uid,
        [Transaction(id="t1", user_id=uid, date=datetime(2026, 5, 1), amount=500000.0, category="Ăn uống", description="Cơm")],
    )
    # Batch 2 in same month & category
    engine.sync_transactions(
        uid,
        [Transaction(id="t2", user_id=uid, date=datetime(2026, 5, 20), amount=250000.0, category="Ăn uống", description="Phở")],
    )

    chunks = engine.vector_store.query(uid, "ăn uống", top_k=5, category="Ăn uống", period="2026-05")
    assert len(chunks) == 1
    assert chunks[0].metrics["total_amount"] == 750000.0
    assert chunks[0].metrics["transaction_count"] == 2


def test_category_correction_cleans_stale_chunk_and_delete_updates():
    engine = _make_isolated_engine(reference_time=datetime(2026, 5, 31), collection_suffix="cleanup")
    uid = "u_clean"

    engine.sync_transactions(
        uid,
        [
            Transaction(id="t1", user_id=uid, date=datetime(2026, 5, 2), amount=2000000.0, category="Hóa đơn & Nhà ở", description="Tiền trọ"),
            Transaction(id="t2", user_id=uid, date=datetime(2026, 5, 5), amount=500000.0, category="Ăn uống", description="Ăn tối"),
        ],
    )

    # Moving the ONLY 'Ăn uống' tx to 'Giải trí' must remove stale 'Ăn uống' vector chunk
    assert engine.handle_category_correction(uid, "t2", new_category="Giải trí") is True
    assert engine.handle_category_correction(uid, "nonexistent", new_category="Giải trí") is False

    old_chunks = engine.vector_store.query(uid, "ăn uống", top_k=5, category="Ăn uống", period="2026-05")
    assert old_chunks == []
    new_chunks = engine.vector_store.query(uid, "giải trí", top_k=5, category="Giải trí", period="2026-05")
    assert len(new_chunks) == 1 and new_chunks[0].metrics["total_amount"] == 500000.0

    # Delete transaction removes it from DB and vector store
    assert engine.delete_transaction(uid, "t2") is True
    assert engine.delete_transaction(uid, "t2") is False
    assert engine.vector_store.query(uid, "giải trí", top_k=5, category="Giải trí", period="2026-05") == []


def test_multi_category_query_and_full_month_anomaly_and_history():
    echo = _EchoLLM("Dựa trên dữ liệu tài chính ghi nhận, chi tiêu của bạn đã được tổng hợp.")
    engine = _make_isolated_engine(
        reference_time=datetime(2026, 5, 31),
        llm_provider=echo,
        collection_suffix="multicat",
    )
    uid = "u_multi"

    # Put an early-month anomaly (May 1) plus 12 later small expenses so it sits outside the recent 10-row slice
    txs = [
        Transaction(id="early_spike", user_id=uid, date=datetime(2026, 5, 1), amount=2000000.0, category="Ăn uống", description="Tiệc lớn"),
        Transaction(id="grab_1", user_id=uid, date=datetime(2026, 5, 10), amount=150000.0, category="Di chuyển", description="Grab"),
    ]
    for day in range(2, 14):
        txs.append(
            Transaction(id=f"small_{day}", user_id=uid, date=datetime(2026, 5, day), amount=40000.0, category="Ăn uống", description="Cơm trưa")
        )
    engine.sync_transactions(uid, txs)

    # Multi-category lookup ("grab và ăn uống") must sum BOTH Di chuyển and Ăn uống
    resp_multi = engine.ask(
        uid,
        "Tháng 05/2026 tôi đi grab và ăn uống hết bao nhiêu tiền?",
        history=[{"role": "user", "content": "Xin chào"}, {"role": "assistant", "content": "Chào bạn!"}],
    )
    expected_total = 2000000.0 + 150000.0 + 12 * 40000.0
    assert resp_multi.metrics["total_expense"] == expected_total
    assert echo.last_prompt is not None and "LỊCH SỬ HỘI THOẠI GẦN ĐÂY" in echo.last_prompt

    # Anomaly query must catch the May 1 spike even though it's not in the newest 10 rows
    resp_anom = engine.ask(uid, "Tháng 05/2026 có khoản chi tiêu nào bất thường không?")
    assert any(t.id == "early_spike" for t in resp_anom.evidence_transactions)
    assert "anomalies" in resp_anom.metrics


def test_intent_precedence_anomaly_vs_comparison():
    normalizer = VietnameseNormalizer(reference_time=datetime(2026, 5, 31))

    # Strong anomaly vocabulary beats a generic comparative word ("tăng") — benchmark q10
    n1 = normalizer.normalize("Có khoản chi tiêu nào bất thường hoặc tăng đột biến trong tháng 05/2026 không?")
    assert n1.intent == "anomaly_check" and n1.is_comparative is False
    assert [s.period_key for s in n1.temporal_scopes] == ["2026-05"]

    # Explicit comparison marker still wins over anomaly vocabulary
    n2 = normalizer.normalize("Chi tiêu ăn uống có tăng đột biến so với tháng trước không?")
    assert n2.intent == "comparison" and n2.is_comparative is True
    assert [s.period_key for s in n2.temporal_scopes] == ["2026-05", "2026-04"]

    # Two explicit periods always mean comparison
    n3 = normalizer.normalize("Khoản chi lớn nhất tháng 5/2026 và tháng 4/2026")
    assert n3.intent == "comparison"

    # Superlative without comparative words stays an outlier lookup
    n4 = normalizer.normalize("Khoản chi lớn nhất của tôi trong tháng 05/2026 là gì?")
    assert n4.intent == "anomaly_check"

    # Generic comparative word without anomaly vocabulary stays a comparison
    n5 = normalizer.normalize("Tháng này tôi tiêu tăng hay giảm?")
    assert n5.intent == "comparison"


def test_anomaly_question_with_tang_dot_bien_runs_detector():
    engine = _make_isolated_engine(reference_time=datetime(2026, 5, 31), collection_suffix="q10")
    from pfm_rag.evaluation.runner import load_benchmark_transactions

    engine.sync_transactions("u_q10", load_benchmark_transactions("u_q10"))
    resp = engine.ask("u_q10", "Có khoản chi tiêu nào bất thường hoặc tăng đột biến trong tháng 05/2026 không?")
    assert resp.execution_trace["query_intent"] == "anomaly_check"
    flagged = [a["transaction_id"] for a in resp.metrics.get("anomalies", [])]
    assert "t05_food_max" in flagged
    assert any(t.id == "t05_food_max" for t in resp.evidence_transactions)


def test_csv_importer_with_bom():
    csv_text = (
        "\ufeffNgày giao dịch,Số tiền ghi nợ,Số tiền ghi có,Danh mục,Nội dung giao dịch\n"
        "01/05/2026,0,15.000.000,Lương,LUONG THANG 5\n"
        "02/05/2026,3.000.000,0,Hóa đơn & Nhà ở,TIEN NHA\n"
    )
    txs = BankCSVImporter.parse_csv(csv_text, user_id="u_csv")
    assert len(txs) == 2
    assert txs[0].is_income is True and txs[0].amount == 15000000.0
    assert txs[1].is_income is False and txs[1].amount == 3000000.0


def test_mock_fallback_opt_out():
    try:
        BudgetRAGEngine(allow_mock_fallback=False)
        # Only allowed to succeed if OPENAI_API_KEY happens to be set in environment
    except ValueError:
        pass


def test_sqlite_thread_safety():
    db = SQLiteDatabaseAdapter(db_path=":memory:")

    def _worker(idx: int) -> None:
        tx = Transaction(
            id=f"tx_{idx}",
            user_id="u_thread",
            date=datetime(2026, 5, 1),
            amount=10000.0 * idx,
            category="Ăn uống",
        )
        db.save_transactions([tx])
        assert db.get_transaction("u_thread", f"tx_{idx}") is not None

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(_worker, range(1, 21)))
    assert len(db.get_transactions("u_thread")) == 20


def test_fastapi_endpoints():
    try:
        from fastapi.testclient import TestClient
    except ImportError:
        return  # Skip if httpx/fastapi not installed in minimal env

    from pfm_rag.server.app import create_app

    engine = _make_isolated_engine(reference_time=datetime(2026, 5, 31), collection_suffix="api")
    api = create_app(engine=engine, api_key="secret-test-key", cors_origins=["http://localhost:3000"])
    client = TestClient(api)

    # Health is public
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json()["auth_enabled"] is True

    # Missing API key -> 401
    r = client.post("/api/chat", json={"user_id": "u1", "question": "hello"})
    assert r.status_code == 401

    headers = {"X-API-Key": "secret-test-key"}

    # Mismatched user_id -> 400
    r = client.post(
        "/api/transactions/sync",
        headers=headers,
        json={
            "user_id": "u1",
            "transactions": [
                {
                    "id": "t1",
                    "user_id": "u2",
                    "date": "2026-05-05T10:00:00",
                    "amount": 50000,
                    "category": "Ăn uống",
                }
            ],
        },
    )
    assert r.status_code == 400

    # Valid sync -> 200
    r = client.post(
        "/api/transactions/sync",
        headers=headers,
        json={
            "user_id": "u1",
            "transactions": [
                {
                    "id": "t1",
                    "user_id": "u1",
                    "date": "2026-05-05T10:00:00",
                    "amount": 50000,
                    "category": "Ăn uống",
                    "description": "Phở bò",
                }
            ],
        },
    )
    assert r.status_code == 200 and r.json()["synced_count"] == 1

    # Chat with Bearer auth
    r = client.post(
        "/api/chat",
        headers={"Authorization": "Bearer secret-test-key"},
        json={"user_id": "u1", "question": "Tháng 05/2026 tôi chi bao nhiêu ăn uống?"},
    )
    assert r.status_code == 200
    assert r.json()["metrics"]["total_expense"] == 50000.0

    # Category correction 404 for unknown id, 200 for existing id
    r = client.post(
        "/api/category-correction",
        headers=headers,
        json={"user_id": "u1", "transaction_id": "missing", "new_category": "Giải trí"},
    )
    assert r.status_code == 404

    r = client.post(
        "/api/category-correction",
        headers=headers,
        json={"user_id": "u1", "transaction_id": "t1", "new_category": "Giải trí"},
    )
    assert r.status_code == 200

    # Delete transaction
    r = client.delete("/api/transactions/t1?user_id=u1", headers=headers)
    assert r.status_code == 200
    r = client.delete("/api/transactions/t1?user_id=u1", headers=headers)
    assert r.status_code == 404


def test_adr0004_targeted_incremental_reindexing():
    """Verify ADR 0004/0015: editing 1 category only re-embeds affected categories + overview."""
    from pfm_rag.adapters.vector import ChromaVectorAdapter

    class _SpyEmbeddingProvider(MockEmbeddingProvider):
        def __init__(self):
            super().__init__()
            self.batch_calls: list[list[str]] = []

        def embed_batch(self, texts: list[str]) -> list[list[float]]:
            self.batch_calls.append(list(texts))
            return super().embed_batch(texts)

    spy_emb = _SpyEmbeddingProvider()
    vec = ChromaVectorAdapter(
        embedding_provider=spy_emb,
        collection_name=f"pfm_test_spy_{id(spy_emb)}",
    )
    engine = BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(":memory:"),
        vector_adapter=vec,
        llm_provider=MockLLMProvider(),
        embedding_provider=spy_emb,
        reference_time=datetime(2026, 5, 31),
    )

    uid = "u_spy"
    engine.sync_transactions(
        uid,
        [
            Transaction(id="t1", user_id=uid, date=datetime(2026, 5, 1), amount=100000.0, category="Ăn uống"),
            Transaction(id="t2", user_id=uid, date=datetime(2026, 5, 2), amount=200000.0, category="Di chuyển"),
            Transaction(id="t3", user_id=uid, date=datetime(2026, 5, 3), amount=300000.0, category="Mua sắm"),
            Transaction(id="t4", user_id=uid, date=datetime(2026, 5, 4), amount=400000.0, category="Giải trí"),
        ],
    )
    spy_emb.batch_calls.clear()

    # Correcting t1 from 'Ăn uống' to 'Di chuyển' should ONLY embed overview + Di chuyển (Ăn uống is deleted),
    # and MUST NOT re-embed 'Mua sắm' or 'Giải trí'!
    assert engine.handle_category_correction(uid, "t1", new_category="Di chuyển", old_category="Ăn uống") is True
    assert len(spy_emb.batch_calls) == 1
    embedded_texts = spy_emb.batch_calls[0]
    assert len(embedded_texts) == 2  # overview + Di chuyển only
    assert not any("Danh mục Mua sắm" in txt for txt in embedded_texts)
    assert not any("Danh mục Giải trí" in txt for txt in embedded_texts)


def test_adr0005_extended_vietnamese_temporal_windows():
    normalizer = VietnameseNormalizer(reference_time=datetime(2026, 5, 20))

    # Aggregated 3-month window
    n1 = normalizer.normalize("3 tháng gần nhất tôi chi bao nhiêu tiền?")
    assert len(n1.temporal_scopes) == 1
    assert n1.temporal_scopes[0].period_key == "LAST-3M"
    assert n1.temporal_scopes[0].start_date == datetime(2026, 3, 1, 0, 0, 0)
    assert n1.temporal_scopes[0].end_date.month == 5

    # Trend / comparative 3-month window splits into 3 discrete monthly scopes
    n2 = normalizer.normalize("Xu hướng chi tiêu 3 tháng gần nhất của tôi thế nào?")
    assert n2.is_comparative is True
    assert [s.period_key for s in n2.temporal_scopes] == ["2026-05", "2026-04", "2026-03"]

    # Quarters
    n3 = normalizer.normalize("Quý 2/2026 tôi chi bao nhiêu?")
    assert n3.temporal_scopes[0].period_key == "2026-Q2"
    assert n3.temporal_scopes[0].start_date == datetime(2026, 4, 1, 0, 0, 0)
    assert n3.temporal_scopes[0].end_date.month == 6

    n4 = normalizer.normalize("So sánh quý này với quý trước")
    assert n4.is_comparative is True
    assert [s.period_key for s in n4.temporal_scopes] == ["2026-Q2", "2026-Q1"]

    # Year & Yesterday
    n5 = normalizer.normalize("Năm 2026 tổng chi tiêu là bao nhiêu?")
    assert n5.temporal_scopes[0].period_key == "2026"

    n6 = normalizer.normalize("Hôm qua tôi ăn uống hết bao nhiêu?")
    assert n6.temporal_scopes[0].period_key == "2026-05-19"


def test_adr0008_multi_period_3_month_comparison():
    engine = _make_isolated_engine(reference_time=datetime(2026, 5, 31), collection_suffix="3m")
    uid = "u_3m"
    engine.sync_transactions(
        uid,
        [
            Transaction(id="m3", user_id=uid, date=datetime(2026, 3, 10), amount=1000000.0, category="Ăn uống"),
            Transaction(id="m4", user_id=uid, date=datetime(2026, 4, 10), amount=1500000.0, category="Ăn uống"),
            Transaction(id="m5", user_id=uid, date=datetime(2026, 5, 10), amount=2000000.0, category="Ăn uống"),
        ],
    )
    resp = engine.ask(uid, "Xu hướng chi tiêu ăn uống 3 tháng gần nhất")
    assert len(resp.metrics["periods_summary"]) == 3
    assert resp.metrics["period_2026-05"]["total_expense"] == 2000000.0
    assert resp.metrics["period_2026-04"]["total_expense"] == 1500000.0
    assert resp.metrics["period_2026-03"]["total_expense"] == 1000000.0


def test_adr0010_deterministic_replacement_fallback_on_hallucination():
    hallucinating_llm = _EchoLLM("Bạn đã chi 99.999.999 VNĐ trong tháng này.")
    engine = _make_isolated_engine(
        reference_time=datetime(2026, 5, 31),
        llm_provider=hallucinating_llm,
        collection_suffix="fallback",
    )
    uid = "u_fb"
    engine.sync_transactions(
        uid,
        [Transaction(id="t1", user_id=uid, date=datetime(2026, 5, 10), amount=250000.0, category="Ăn uống", description="Bún bò")],
    )
    resp = engine.ask(uid, "Tháng 05/2026 tôi chi bao nhiêu ăn uống?")
    assert resp.verification_status == "failed"
    # Hallucinated figure MUST be replaced, not kept in the emitted answer
    assert "99.999.999" not in resp.answer
    assert "250.000 VNĐ" in resp.answer
    assert "99.999.999" in resp.execution_trace["rejected_draft"]


def test_adr0011_evaluation_dataset_size_and_exporters():
    from pfm_rag.evaluation.runner import EvaluationRunner, load_benchmark_transactions

    runner = EvaluationRunner()
    assert len(runner.dataset) >= 25

    engine = _make_isolated_engine(reference_time=datetime(2026, 5, 31), collection_suffix="eval28")
    engine.sync_transactions("eval_user_01", load_benchmark_transactions("eval_user_01"))
    summary = runner.run_benchmark(engine, "eval_user_01")
    assert summary["total_questions"] == len(runner.dataset)
    assert summary["mean_context_precision"] == 1.0
    assert summary["mean_context_recall"] == 1.0

    md = runner.to_markdown_table(summary, include_details=True)
    assert "| **Faithfulness** |" in md and "q28" in md
    latex = runner.to_latex_table(summary)
    assert r"\begin{table}" in latex and r"\bottomrule" in latex


def test_adr0012_local_sentence_transformer_adapter():
    from pfm_rag.adapters.providers import SentenceTransformerEmbeddingProvider

    class _FakeSTModel:
        def encode(self, texts, normalize_embeddings=True, show_progress_bar=False):
            return [[0.5, 0.5, 0.5, 0.5] for _ in texts]

    provider = SentenceTransformerEmbeddingProvider(model_instance=_FakeSTModel())
    assert provider.model_name == "bkai-foundation-models/vietnamese-bi-encoder"
    vec = provider.embed_text("Tiền ăn trưa")
    assert vec == [0.5, 0.5, 0.5, 0.5]
    batch = provider.embed_batch(["a", "b"])
    assert len(batch) == 2


def test_adr0006_postgresql_adapter_contract():
    from pfm_rag.adapters.db import PostgreSQLDatabaseAdapter

    # Validate DSN guard
    try:
        PostgreSQLDatabaseAdapter(dsn="")
        assert False, "Expected ValueError for empty DSN"
    except ValueError:
        pass

    # Exercise SQL execution path with a lightweight in-memory mock driver
    executed: list[tuple[str, object]] = []

    class _FakeCursor:
        def __init__(self):
            self.rowcount = 1
            self._last_sql = ""

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, sql, params=None):
            self._last_sql = sql
            executed.append((sql, params))

        def executemany(self, sql, seq):
            executed.append((sql, list(seq)))

        def fetchone(self):
            if "total_income" in self._last_sql:
                return {"total_income": 1000000.0}
            if "AVG(amount)" in self._last_sql:
                return {"count": 1, "total": 200000.0, "avg_amount": 200000.0, "max_amount": 200000.0, "min_amount": 200000.0}
            return {
                "id": "pg1",
                "user_id": "u_pg",
                "date": datetime(2026, 5, 5),
                "amount": 200000.0,
                "category": "Ăn uống",
                "description": "Phở",
                "wallet_type": "VCB",
                "is_income": False,
                "metadata": {"bank": "vcb"},
            }

        def fetchall(self):
            if "GROUP BY category" in self._last_sql:
                return [{"category": "Ăn uống", "cat_total": 200000.0, "cat_count": 1}]
            return [self.fetchone()]

    class _FakeConn:
        def cursor(self, *args, **kwargs):
            return _FakeCursor()

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            pass

    class _FakePsycopg:
        @staticmethod
        def connect(dsn, row_factory=None):
            return _FakeConn()

    adapter = PostgreSQLDatabaseAdapter.__new__(PostgreSQLDatabaseAdapter)
    adapter.dsn = "postgresql://localhost/test"
    adapter._driver_name = "psycopg"
    adapter._driver = (_FakePsycopg, None)
    adapter._init_db()

    tx = Transaction(id="pg1", user_id="u_pg", date=datetime(2026, 5, 5), amount=200000.0, category="Ăn uống", metadata={"bank": "vcb"})
    adapter.save_transactions([tx])
    got = adapter.get_transaction("u_pg", "pg1")
    assert got is not None and got.metadata == {"bank": "vcb"}
    metrics = adapter.compute_period_metrics("u_pg", datetime(2026, 5, 1), datetime(2026, 5, 31))
    assert metrics["total_expense"] == 200000.0 and metrics["total_income"] == 1000000.0
    assert adapter.delete_transaction("u_pg", "pg1") is True


def test_openai_compatible_local_llm_auto_model_and_think_strip():
    import os
    from types import SimpleNamespace
    from pfm_rag.adapters.providers import OpenAILLMProvider

    env_keys = ("PFM_RAG_LLM_API_KEY", "PFM_RAG_LLM_MODEL", "PFM_RAG_LLM_BASE_URL", "OPENAI_API_KEY", "OPENAI_BASE_URL")
    saved = {k: os.environ.pop(k, None) for k in env_keys}
    try:
        provider = OpenAILLMProvider(base_url="http://127.0.0.1:8888/v1")
        assert provider.base_url == "http://127.0.0.1:8888/v1"
        assert provider.model == "auto"
        assert provider.api_key == "local-no-key"

        captured: dict = {}

        class _FakeCompletions:
            def create(self, model, messages, temperature):
                captured["model"] = model
                return SimpleNamespace(
                    choices=[
                        SimpleNamespace(
                            message=SimpleNamespace(
                                content="<thought>nháp 999.999đ</thought>Tổng chi tiêu là 500.000 VNĐ."
                            )
                        )
                    ]
                )

        class _FakeModels:
            def list(self):
                return SimpleNamespace(data=[SimpleNamespace(id="unsloth/gemma-4-12B-it-qat-GGUF")])

        provider.client = SimpleNamespace(
            models=_FakeModels(),
            chat=SimpleNamespace(completions=_FakeCompletions()),
        )

        out = provider.generate("Hỏi thử", system_prompt="Hệ thống")
        assert captured["model"] == "unsloth/gemma-4-12B-it-qat-GGUF"
        assert out == "Tổng chi tiêu là 500.000 VNĐ."

        # Fallback to 'default' when /v1/models fails
        class _BrokenModels:
            def list(self):
                raise RuntimeError("models endpoint disabled")

        provider.client = SimpleNamespace(
            models=_BrokenModels(),
            chat=SimpleNamespace(completions=_FakeCompletions()),
        )
        out2 = provider.generate("Hỏi thử")
        assert captured["model"] == "default"
        assert out2 == "Tổng chi tiêu là 500.000 VNĐ."
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


def test_openai_compatible_remote_embedding_auto_model():
    import os
    from types import SimpleNamespace
    from pfm_rag.adapters.providers import OpenAIEmbeddingProvider

    env_keys = ("PFM_RAG_EMBEDDING_API_KEY", "PFM_RAG_EMBEDDING_MODEL", "PFM_RAG_EMBEDDING_BASE_URL", "OPENAI_API_KEY")
    saved = {k: os.environ.pop(k, None) for k in env_keys}
    try:
        provider = OpenAIEmbeddingProvider(base_url="http://192.168.1.50:8888/v1")
        assert provider.base_url == "http://192.168.1.50:8888/v1"
        assert provider.model == "auto"
        assert provider.api_key == "local-no-key"

        captured: dict = {}

        class _FakeEmbeddings:
            def create(self, input, model):
                captured["model"] = model
                return SimpleNamespace(
                    data=[SimpleNamespace(embedding=[0.1, 0.2, 0.3]) for _ in input]
                )

        class _FakeModels:
            def list(self):
                return SimpleNamespace(data=[SimpleNamespace(id="unsloth/bge-m3-GGUF")])

        provider.client = SimpleNamespace(
            models=_FakeModels(),
            embeddings=_FakeEmbeddings(),
        )

        vec = provider.embed_text("Chi tiêu ăn uống tháng 5")
        assert captured["model"] == "unsloth/bge-m3-GGUF"
        assert vec == [0.1, 0.2, 0.3]

        batch = provider.embed_batch(["a", "b"])
        assert len(batch) == 2
    finally:
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


def test_budgetbot_taxonomy_normalizer_vi_and_en():
    norm = VietnameseNormalizer(reference_time=datetime(2026, 5, 20), taxonomy="budgetbot")

    assert norm.extract_categories("Tháng này tiền ăn uống và cafe bao nhiêu?") == ["Food"]
    assert norm.extract_categories("Chi phí đi grab và đổ xăng") == ["Transport"]
    assert norm.extract_categories("Mua sắm shopee hết bao nhiêu?") == ["Shopping"]
    assert norm.extract_categories("Tiền điện nước, internet fpt và tiền trọ") == ["Utilities"]
    assert norm.extract_categories("Xem phim CGV giải trí") == ["Entertainment"]
    assert norm.extract_categories("Mua thuốc nhà thuốc Long Châu") == ["Health"]
    assert norm.extract_categories("Gia hạn Netflix và Spotify") == ["Subscriptions"]
    assert norm.extract_categories("Chuyển khoản tiết kiệm và trả nợ") == ["Transfer"]
    assert norm.extract_categories("Lương và thu nhập tháng này") == ["Income"]
    assert norm.extract_categories("Các khoản danh mục khác") == ["Other"]

    # English query + YYYY-MM scope + metric intent
    q_en = norm.normalize("How much did I spend on Food in 2026-03?")
    assert q_en.target_categories == ["Food"]
    assert q_en.intent == "metric_lookup"
    assert [s.period_key for s in q_en.temporal_scopes] == ["2026-03"]

    # English comparison with Month YYYY
    q_cmp = norm.normalize("Compare my spending in April 2026 vs March 2026")
    assert q_cmp.is_comparative is True
    assert q_cmp.intent == "comparison"
    assert [s.period_key for s in q_cmp.temporal_scopes] == ["2026-04", "2026-03"]

    # English verb 'be' must NOT trigger Transport, and 'other' phrase must NOT trigger Other
    q_clean = norm.normalize("Will there be any other unusual spending this month?")
    assert q_clean.target_categories == []
    assert q_clean.intent == "anomaly_check"

    # Savings question ("tiết kiệm") must NOT misclassify into Transfer category
    q_save = norm.normalize("Tháng 05/2026 tôi tiết kiệm được bao nhiêu tiền?")
    assert q_save.target_categories == []
    assert q_save.intent == "metric_lookup"

    # Explicit all-time scope
    q_all = norm.normalize("All time spending summary")
    assert q_all.temporal_scopes[0].period_key == "ALL"


def test_income_query_returns_overview_and_income_evidence():
    norm = VietnameseNormalizer(reference_time=datetime(2026, 5, 31), taxonomy="budgetbot")
    emb = MockEmbeddingProvider()
    vec = ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_inc_{id(emb)}")
    engine = BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(":memory:"),
        vector_adapter=vec,
        llm_provider=MockLLMProvider(),
        embedding_provider=emb,
        normalizer=norm,
    )
    uid = "u_income"
    engine.sync_transactions(
        uid,
        [
            Transaction(id="inc1", user_id=uid, date=datetime(2026, 5, 1), amount=18000000.0, category="Income", description="Monthly Salary", is_income=True),
            Transaction(id="exp1", user_id=uid, date=datetime(2026, 5, 2), amount=500000.0, category="Food", description="Dinner", is_income=False),
        ],
    )
    resp = engine.ask(uid, "Tổng thu nhập tháng 05/2026 của tôi là bao nhiêu?")
    assert resp.metrics["total_income"] == 18000000.0
    assert resp.evidence_transactions
    assert resp.evidence_transactions[0].id == "inc1"
    assert resp.evidence_transactions[0].is_income is True


def test_budget_caps_context_passes_faithfulness_verification():
    norm = VietnameseNormalizer(reference_time=datetime(2026, 5, 31), taxonomy="budgetbot")
    echo = _EchoLLM(
        "Tháng 05/2026 bạn đã chi 2.000.000 VNĐ cho Food trên hạn mức 2.500.000 VNĐ (80%, còn lại 500.000 VNĐ)."
    )
    emb = MockEmbeddingProvider()
    vec = ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_caps_{id(emb)}")
    engine = BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(":memory:"),
        vector_adapter=vec,
        llm_provider=echo,
        embedding_provider=emb,
        normalizer=norm,
        budget_caps_provider=lambda _uid: {"Food": 2500000.0},
    )
    uid = "u_caps"
    engine.sync_transactions(
        uid,
        [Transaction(id="f1", user_id=uid, date=datetime(2026, 5, 10), amount=2000000.0, category="Food", description="Highlands")],
    )
    resp = engine.ask(uid, "Tháng 05/2026 tiền ăn uống so với hạn mức thế nào?")
    assert resp.verification_status == "passed"
    assert resp.faithfulness_score == 1.0
    assert resp.execution_trace["query_intent"] == "metric_lookup"
    assert resp.execution_trace["is_comparative"] is False
    assert resp.metrics["budget_caps"]["Food"]["remaining"] == 500000.0
    assert echo.last_prompt is not None and "HẠN MỨC NGÂN SÁCH" in echo.last_prompt


def test_reindex_user_and_has_user_chunks():
    emb = MockEmbeddingProvider()
    vec = ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_reidx_{id(emb)}")
    db = SQLiteDatabaseAdapter(":memory:")
    engine = BudgetRAGEngine(
        db_adapter=db,
        vector_adapter=vec,
        llm_provider=MockLLMProvider(),
        embedding_provider=emb,
        reference_time=datetime(2026, 5, 31),
    )
    uid = "u_backfill"
    assert vec.has_user_chunks(uid) is False
    # Write directly to DB bypassing engine.sync_transactions
    db.save_transactions(
        [
            Transaction(id="b1", user_id=uid, date=datetime(2026, 5, 3), amount=120000.0, category="Ăn uống", description="Bún"),
            Transaction(id="b2", user_id=uid, date=datetime(2026, 5, 4), amount=80000.0, category="Di chuyển", description="Grab"),
        ]
    )
    count = engine.reindex_user(uid)
    assert count == 3  # overview + Ăn uống + Di chuyển
    assert vec.has_user_chunks(uid) is True
    assert vec.has_user_chunks("other_user") is False


def test_langchain_llm_provider_lcel_and_think_strip():
    from langchain_core.runnables import RunnableLambda
    from pydantic import BaseModel
    from pfm_rag.adapters.providers import LangChainLLMProvider

    class _StructuredReply(BaseModel):
        total: float
        note: str

    def _fake_chat(_prompt_val):
        text = str(_prompt_val)
        if "JSON_TEST" in text:
            return '<thought>draft 999</thought>\n```json\n{"total": 500000, "note": "ok"}\n```'
        return "<thought>nháp 999.999đ</thought>Tổng chi tiêu là 500.000 VNĐ."

    lc_provider = LangChainLLMProvider(chat_model=RunnableLambda(_fake_chat))
    assert lc_provider.generate("Hỏi thử", system_prompt="Hệ thống") == "Tổng chi tiêu là 500.000 VNĐ."

    parsed = lc_provider.generate_json("JSON_TEST", system_prompt="Return JSON", schema=_StructuredReply)
    assert parsed == {"total": 500000.0, "note": "ok"}

    emb = MockEmbeddingProvider()
    vec = ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_lc_{id(emb)}")
    engine = BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(":memory:"),
        vector_adapter=vec,
        llm_provider=lc_provider,
        embedding_provider=emb,
        reference_time=datetime(2026, 5, 31),
    )
    uid = "u_lc"
    engine.sync_transactions(
        uid,
        [Transaction(id="lc1", user_id=uid, date=datetime(2026, 5, 10), amount=500000.0, category="Ăn uống", description="Lẩu")],
    )
    resp = engine.ask(uid, "Tháng 05/2026 tôi chi bao nhiêu ăn uống?")
    assert resp.verification_status == "passed"
    assert resp.faithfulness_score == 1.0
    assert resp.execution_trace["mock_llm"] is False
    assert resp.execution_trace["llm_framework"] == "langchain"


def test_langchain_openai_compatible_auto_model_switching():
    import os
    from types import SimpleNamespace
    from langchain_core.runnables import RunnableLambda
    from pfm_rag.adapters.providers import LangChainLLMProvider, _pick_active_model_id

    # Verify loaded model preference on Unsloth Studio /v1/models payloads
    assert _pick_active_model_id(
        [
            {"id": "unsloth/unloaded-model", "loaded": False, "status": {"value": "unloaded"}},
            {"id": "unsloth/loaded-model", "loaded": True, "status": {"value": "loaded"}},
        ]
    ) == "unsloth/loaded-model"
    assert _pick_active_model_id([{"id": "first-model"}, {"id": "second-model"}]) == "first-model"
    assert _pick_active_model_id([SimpleNamespace(id="obj-unloaded", loaded=False), SimpleNamespace(id="obj-loaded", loaded=True)]) == "obj-loaded"

    env_keys = (
        "PFM_RAG_LLM_PROVIDER",
        "PFM_RAG_LLM_API_KEY",
        "PFM_RAG_LLM_MODEL",
        "PFM_RAG_LLM_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OLLAMA_BASE_URL",
    )
    saved = {k: os.environ.pop(k, None) for k in env_keys}
    try:
        active_models = iter(["unsloth/model-A", "unsloth/model-B"])
        built_models: list[str] = []

        provider = LangChainLLMProvider.from_config(
            provider="langchain",
            base_url="http://127.0.0.1:8888/v1",
            model_resolver=lambda: next(active_models),
        )
        assert provider.model == "auto"
        assert provider.api_key == "local-no-key"
        assert provider.provider_name == "openai_compatible"

        def _fake_builder(target_model: str):
            built_models.append(target_model)
            return RunnableLambda(lambda _inp, m=target_model: f"<thought>trace</thought>model={m}")

        provider._build_openai_chat_model = _fake_builder  # type: ignore[method-assign]

        out1 = provider.generate("Ping 1", system_prompt="Sys")
        out2 = provider.generate("Ping 2", system_prompt="Sys")
        assert out1 == "model=unsloth/model-A"
        assert out2 == "model=unsloth/model-B"
        assert built_models == ["unsloth/model-A", "unsloth/model-B"]
        assert provider.active_model == "unsloth/model-B"

        # BudgetRAGEngine defaults to LangChainLLMProvider when PFM_RAG_LLM_BASE_URL is set
        os.environ["PFM_RAG_LLM_BASE_URL"] = "http://127.0.0.1:8888/v1"
        emb = MockEmbeddingProvider()
        vec = ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_lc_env_{id(emb)}")
        engine = BudgetRAGEngine(
            db_adapter=SQLiteDatabaseAdapter(":memory:"),
            vector_adapter=vec,
            embedding_provider=emb,
            reference_time=datetime(2026, 5, 31),
        )
        assert isinstance(engine.llm, LangChainLLMProvider)
        assert engine.llm.provider_name == "openai_compatible"
        assert engine.llm.model == "auto"

        # Opt-in raw SDK fallback when explicitly requested
        os.environ["PFM_RAG_LLM_PROVIDER"] = "openai_raw"
        from pfm_rag.adapters.providers import OpenAILLMProvider
        engine_raw = BudgetRAGEngine(
            db_adapter=SQLiteDatabaseAdapter(":memory:"),
            vector_adapter=ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_raw_env_{id(emb)}"),
            embedding_provider=emb,
            reference_time=datetime(2026, 5, 31),
        )
        assert isinstance(engine_raw.llm, OpenAILLMProvider)
    finally:
        for k in env_keys:
            os.environ.pop(k, None)
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


def test_langchain_gemini_and_ollama_provider_factories():
    import os
    import sys
    from types import ModuleType
    from langchain_core.runnables import RunnableLambda
    from pfm_rag.adapters.providers import LangChainLLMProvider

    env_keys = (
        "PFM_RAG_LLM_PROVIDER",
        "PFM_RAG_LLM_API_KEY",
        "PFM_RAG_LLM_MODEL",
        "PFM_RAG_LLM_BASE_URL",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OLLAMA_BASE_URL",
    )
    saved_env = {k: os.environ.pop(k, None) for k in env_keys}
    saved_mods = {
        m: sys.modules.get(m) for m in ("langchain_google_genai", "langchain_ollama")
    }
    captured: list[tuple[str, dict]] = []

    class _FakeGemini(RunnableLambda):
        def __init__(self, **kwargs):
            captured.append(("gemini", kwargs))
            super().__init__(lambda _inp: "Gemini LCEL OK")

    class _FakeOllama(RunnableLambda):
        def __init__(self, **kwargs):
            captured.append(("ollama", kwargs))
            super().__init__(lambda _inp: "Ollama LCEL OK")

    fake_gem_mod = ModuleType("langchain_google_genai")
    fake_gem_mod.ChatGoogleGenerativeAI = _FakeGemini  # type: ignore[attr-defined]
    fake_ol_mod = ModuleType("langchain_ollama")
    fake_ol_mod.ChatOllama = _FakeOllama  # type: ignore[attr-defined]

    try:
        sys.modules["langchain_google_genai"] = fake_gem_mod
        sys.modules["langchain_ollama"] = fake_ol_mod

        os.environ["GEMINI_API_KEY"] = "fake-gem-key"
        gem_provider = LangChainLLMProvider.from_env()
        assert gem_provider.provider_name == "gemini"
        assert gem_provider.model == "gemini-2.0-flash"
        assert gem_provider.generate("Hello Gemini") == "Gemini LCEL OK"
        assert captured[-1][0] == "gemini" and captured[-1][1]["google_api_key"] == "fake-gem-key"

        os.environ.pop("GEMINI_API_KEY", None)
        os.environ["OLLAMA_BASE_URL"] = "http://localhost:11434"
        ol_provider = LangChainLLMProvider.from_env()
        assert ol_provider.provider_name == "ollama"
        assert ol_provider.model == "qwen2.5:7b"
        assert ol_provider.base_url == "http://localhost:11434"
        assert ol_provider.generate("Hello Ollama") == "Ollama LCEL OK"
        assert captured[-1][0] == "ollama" and captured[-1][1]["model"] == "qwen2.5:7b"
    finally:
        for mod_name, prev in saved_mods.items():
            if prev is None:
                sys.modules.pop(mod_name, None)
            else:
                sys.modules[mod_name] = prev
        for k in env_keys:
            os.environ.pop(k, None)
        for k, v in saved_env.items():
            if v is not None:
                os.environ[k] = v


def test_upgraded_investigative_rag_groups_a_b_c_d():
    """End-to-end verification of all 4 investigative query groups (A, B, C, D) + What-if + structured UI."""
    norm = VietnameseNormalizer(reference_time=datetime(2026, 5, 31, 23, 59, 59), taxonomy="budgetbot")
    emb = MockEmbeddingProvider()
    vec = ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_investigate_{id(emb)}")

    fake_advisor_ctx = {
        "forecast": {
            "month": "2026-05",
            "daily_burn_rate": 300000.0,
            "current_expense": 5000000.0,
            "projected_expense": 9000000.0,
            "projected_net": 5000000.0,
            "days_elapsed": 20,
            "days_remaining": 11,
            "baseline": {"avg_income": 15000000.0, "avg_expense": 10000000.0, "avg_net": 5000000.0},
            "cap_forecasts": [],
            "recurring_leaks": [
                {"pattern": "Highlands Coffee", "category": "Food", "count": 4, "total_amount": 300000.0, "annualized_impact": 3600000.0},
                {"pattern": "Grab", "category": "Transport", "count": 5, "total_amount": 500000.0, "annualized_impact": 6000000.0},
            ],
        },
        "goals": [
            {
                "id": "g1",
                "name": "Mua Laptop",
                "target_amount": 20000000.0,
                "target_months": 4,
                "monthly_required": 5000000.0,
            }
        ],
    }

    engine = BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(":memory:"),
        vector_adapter=vec,
        llm_provider=MockLLMProvider(),
        embedding_provider=emb,
        normalizer=norm,
        advisor_context_provider=lambda _u, _m: fake_advisor_ctx,
    )
    uid = "u_inv"
    engine.sync_transactions(
        uid,
        [
            # April 2026 (last month): Shopee, Lazada, Tiki + Food baseline
            Transaction(id="a1", user_id=uid, date=datetime(2026, 4, 5), amount=450000.0, category="Shopping", description="Shopee quan ao"),
            Transaction(id="a2", user_id=uid, date=datetime(2026, 4, 10), amount=300000.0, category="Shopping", description="Lazada tai nghe"),
            Transaction(id="a3", user_id=uid, date=datetime(2026, 4, 15), amount=750000.0, category="Shopping", description="Tiki ban phim co"),
            Transaction(id="a4", user_id=uid, date=datetime(2026, 4, 18), amount=120000.0, category="Shopping", description="Lazada op lung"),
            Transaction(id="a5", user_id=uid, date=datetime(2026, 4, 20), amount=200000.0, category="Food", description="Com van phong"),
            Transaction(id="a6", user_id=uid, date=datetime(2026, 4, 22), amount=65000.0, category="Food", description="Highlands"),
            # May 2026 (this month): coffee/milk tea brands WITHOUT word 'cà phê', Grab, Minh transfer, weekend/weekday, Food > 500k
            Transaction(id="m1", user_id=uid, date=datetime(2026, 5, 2), amount=65000.0, category="Food", description="Highlands Q1"),       # Sat
            Transaction(id="m2", user_id=uid, date=datetime(2026, 5, 3), amount=55000.0, category="Food", description="Phuc Long tra dao"),  # Sun
            Transaction(id="m3", user_id=uid, date=datetime(2026, 5, 6), amount=70000.0, category="Food", description="Katinat"),            # Wed
            Transaction(id="m4", user_id=uid, date=datetime(2026, 5, 9), amount=90000.0, category="Food", description="Starbucks"),          # Sat
            Transaction(id="m5", user_id=uid, date=datetime(2026, 5, 10), amount=120000.0, category="Transport", description="GrabBike di lam"),  # Sun
            Transaction(id="m6", user_id=uid, date=datetime(2026, 5, 12), amount=180000.0, category="Transport", description="GrabCar san bay"),  # Tue
            Transaction(id="m7", user_id=uid, date=datetime(2026, 5, 13), amount=300000.0, category="Transport", description="Do xang Petrolimex"), # Wed
            Transaction(id="m8", user_id=uid, date=datetime(2026, 5, 15), amount=850000.0, category="Transfer", description="Chuyen khoan cho Minh"),
            Transaction(id="m9", user_id=uid, date=datetime(2026, 5, 22), amount=720000.0, category="Food", description="Nha hang Hai san"),   # Fri (last week of May 2026: May 18-24)
            Transaction(id="m10", user_id=uid, date=datetime(2026, 5, 28), amount=15000000.0, category="Income", description="Luong T5", is_income=True),
        ],
    )

    # Group A1: Exact merchant lookup (Grab only, NOT Petrolimex!)
    r_grab = engine.ask(uid, "Tháng này tôi đi Grab hết bao nhiêu tiền, mấy chuyến?")
    assert r_grab.metrics["total_expense"] == 300000.0
    assert r_grab.metrics["transaction_count"] == 2
    assert r_grab.summary_cards and r_grab.suggested_actions and r_grab.follow_up_suggestions

    # Group A2: Fuzzy semantic coffee/milk tea across 3 months (Highlands, Phuc Long, Katinat, Starbucks)
    r_coffee = engine.ask(uid, "3 tháng gần đây tôi tốn bao nhiêu cho cà phê / trà sữa?")
    assert r_coffee.metrics["total_expense"] == (65000.0 + 65000.0 + 55000.0 + 70000.0 + 90000.0)
    assert r_coffee.metrics["transaction_count"] == 5

    # Group A3: Transfer related to proper name 'Minh' in current quarter
    r_minh = engine.ask(uid, "Tìm các khoản chuyển khoản liên quan đến Minh trong quý này.")
    assert r_minh.metrics["total_expense"] == 850000.0
    assert r_minh.metrics["transaction_count"] == 1
    assert r_minh.evidence_transactions[0].id == "m8"

    # Group B1: Top 5 largest expenses this quarter (m7 and a2 tie at 300k; newer m7 ranks first)
    r_top5 = engine.ask(uid, "Top 5 khoản chi lớn nhất quý này là gì?")
    assert r_top5.metrics["top_n"] == 5
    assert [it["id"] for it in r_top5.metrics["top_n_items"]] == ["m8", "a3", "m9", "a1", "m7"]
    assert r_top5.metrics["top_n_total"] == (850000.0 + 750000.0 + 720000.0 + 450000.0 + 300000.0)

    # Group B2: Amount range > 500k in Food (last week: May 18-24)
    r_gt500 = engine.ask(uid, "Tuần rồi có khoản Ăn uống nào trên 500k không?")
    assert r_gt500.metrics["total_expense"] == 720000.0
    assert r_gt500.metrics["transaction_count"] == 1
    assert r_gt500.evidence_transactions[0].id == "m9"

    # Group B3: Weekend vs Weekday habit comparison
    r_wk = engine.ask(uid, "Tháng này cuối tuần hay ngày thường tôi tiêu tiền nhiều hơn?")
    dtc = r_wk.metrics["day_type_comparison"]
    assert dtc["weekend_total"] == (65000.0 + 55000.0 + 90000.0 + 120000.0)  # 330k
    assert dtc["weekday_total"] == (70000.0 + 180000.0 + 300000.0 + 850000.0 + 720000.0)  # 2,120k
    assert dtc["higher_side"] == "weekday"

    # Group C1: Root-cause 'Why?' comparison
    r_why = engine.ask(uid, "Tại sao tháng này tiền Ăn uống tăng mạnh so với tháng trước?")
    assert r_why.execution_trace["is_why_query"] is True
    assert r_why.metrics["difference_amount"] == ((65000 + 55000 + 70000 + 90000 + 720000) - (200000 + 65000))
    assert r_why.metrics.get("root_cause_drivers")
    assert r_why.metrics["root_cause_drivers"][0]["merchant"] == "Nha hang Hai san"

    # Group C2: Goal pace & What-if simulation with live-style verified numbers
    r_goal = engine.ask(uid, "Với tốc độ chi hiện tại, tôi có kịp đạt mục tiêu Mua Laptop 20 triệu không?")
    assert r_goal.execution_trace["advisor_intent"] == "goal"
    assert r_goal.metrics["goals"][0]["target_amount"] == 20000000.0
    assert r_goal.metrics["goals"][0]["months_at_current_pace"] == 4

    r_whatif = engine.ask(
        uid,
        "Nếu cắt 50% khoản rò rỉ cà phê và Grab thì mỗi tháng dư thêm bao nhiêu, rút ngắn Goal được mấy tháng?",
    )
    assert r_whatif.execution_trace["advisor_intent"] == "what_if"
    wi = r_whatif.metrics["what_if"]
    assert wi["cut_pct"] == 50.0
    # Matched coffee (280k) + Grab (300k) = 580k -> 50% = 290k/month
    assert wi["monthly_target_spend"] == 580000.0
    assert wi["monthly_savings_gain"] == 290000.0
    assert wi["new_monthly_surplus"] == 5290000.0
    assert wi["goal_name"] == "Mua Laptop"
    # Verify FaithfulnessVerifier accepts exact What-if numbers
    passed, score, disc = FaithfulnessVerifier.verify(
        "Nếu cắt 50% nhóm cà phê và Grab (580.000 VNĐ/tháng), bạn dư thêm 290.000 VNĐ/tháng, "
        "nâng thặng dư lên 5.290.000 VNĐ/tháng cho mục tiêu 20.000.000 VNĐ.",
        r_whatif.metrics,
        r_whatif.evidence_transactions,
    )
    assert passed is True and score == 1.0, f"Unexpected discrepancies: {disc}"

    # Group D: 3-turn conversational drill-down chain!
    h1 = [{"role": "user", "content": "Tháng trước tôi chi Shopee hết bao nhiêu?"}, {"role": "assistant", "content": "450.000 VNĐ"}]
    r_t2 = engine.ask(uid, "Còn Lazada hay Tiki thì sao?", history=h1)
    assert r_t2.execution_trace["temporal_scopes"][0]["period_key"] == "2026-04"
    assert r_t2.metrics["total_expense"] == (300000.0 + 750000.0 + 120000.0)
    assert r_t2.metrics["transaction_count"] == 3

    h2 = h1 + [
        {"role": "user", "content": "Còn Lazada hay Tiki thì sao?"},
        {"role": "assistant", "content": "Tổng 1.170.000 VNĐ"},
    ]
    r_t3 = engine.ask(uid, "Liệt kê 2 đơn đắt nhất trong đó.", history=h2)
    assert r_t3.execution_trace["temporal_scopes"][0]["period_key"] == "2026-04"
    assert r_t3.metrics["top_n"] == 2
    assert [it["id"] for it in r_t3.metrics["top_n_items"]] == ["a3", "a2"]
    assert r_t3.metrics["top_n_total"] == (750000.0 + 300000.0)


def test_dual_level_tx_vector_search_feeds_sql_reaggregation():
    """Verify Path B (transaction-level ChromaDB vector search) unions candidate IDs into deterministic SQL."""
    from pfm_rag.adapters.providers import EmbeddingProvider

    class _SemanticFakeEmbedding(EmbeddingProvider):
        # Assigns near-identical vectors to 'cà phê' and 'bạc xỉu' (NOT in keyword dictionary!)
        def embed_text(self, text: str) -> list[float]:
            low = text.lower()
            if any(k in low for k in ("cà phê", "ca phe", "bạc xỉu", "bac xiu")):
                return [0.99, 0.05, 0.0, 0.0]
            return [0.0, 0.0, 0.99, 0.05]

        def embed_batch(self, texts: list[str]) -> list[list[float]]:
            return [self.embed_text(t) for t in texts]

    emb = _SemanticFakeEmbedding()
    vec = ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_semtx_{id(emb)}")
    engine = BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(":memory:"),
        vector_adapter=vec,
        llm_provider=MockLLMProvider(),
        embedding_provider=emb,
        normalizer=VietnameseNormalizer(reference_time=datetime(2026, 5, 31), taxonomy="budgetbot"),
    )
    uid = "u_sem"
    engine.sync_transactions(
        uid,
        [
            Transaction(id="s1", user_id=uid, date=datetime(2026, 5, 5), amount=45000.0, category="Food", description="Bac xiu da"),
            Transaction(id="s2", user_id=uid, date=datetime(2026, 5, 8), amount=55000.0, category="Food", description="Highlands"),
            Transaction(id="s3", user_id=uid, date=datetime(2026, 5, 9), amount=300000.0, category="Utilities", description="Tien dien EVN"),
        ],
    )

    # 'cà phê' finds BOTH 'Highlands' (SQL concept) AND 'Bac xiu da' (Path B Vector Search) -> exact SQL sum = 100k!
    resp = engine.ask(uid, "Tháng 05/2026 tôi tốn bao nhiêu cho cà phê?")
    assert resp.metrics["total_expense"] == 100000.0
    assert resp.metrics["transaction_count"] == 2
    assert {t.id for t in resp.evidence_transactions} == {"s1", "s2"}


def test_langchain_streaming_strips_chunked_thoughts_and_tunnel_defaults():
    import os
    import langchain_openai
    from langchain_core.runnables import Runnable
    from pydantic import BaseModel
    from pfm_rag.adapters.providers import LangChainLLMProvider

    class _StreamJsonSchema(BaseModel):
        total: float
        note: str

    class _ChunkedStreamingChat(Runnable):
        def __init__(self):
            super().__init__()
            self.stream_calls = 0
            self.invoke_calls = 0

        def invoke(self, input, config=None, **kwargs):
            self.invoke_calls += 1
            return "invoked"

        def stream(self, input, config=None, **kwargs):
            self.stream_calls += 1
            text = str(input)
            if "JSON_STREAM" in text:
                chunks = [
                    "<|thought|>plan",
                    " step 1<|/thought|>",
                    '{"total": ',
                    '250000, "note": "stream_ok"}',
                ]
            else:
                chunks = [
                    "<tho",
                    "ught>nhap ",
                    "999.999đ</tho",
                    "ught>\nTổng ",
                    "chi tiêu: ",
                    "250.000 VNĐ.",
                ]
            for ch in chunks:
                yield ch

    stream_chat = _ChunkedStreamingChat()
    lc = LangChainLLMProvider(chat_model=stream_chat, provider="tunnel_stream_test")
    assert lc.use_streaming is True
    assert lc.timeout == 120.0

    # 1. Streamed chunked <thought> and <|thought|> blocks are stripped across chunk boundaries
    out = lc.generate("Hỏi stream", system_prompt="Hệ thống")
    assert out == "Tổng chi tiêu: 250.000 VNĐ."
    assert stream_chat.stream_calls == 1
    assert stream_chat.invoke_calls == 0

    parsed = lc.generate_json("JSON_STREAM", system_prompt="Return JSON", schema=_StreamJsonSchema)
    assert parsed == {"total": 250000.0, "note": "stream_ok"}
    assert stream_chat.stream_calls == 2

    # 2 & 3. Custom base_url defaults (use_streaming=True, timeout=120.0, max_retries=0)
    # and PFM_RAG_LLM_ENABLE_THINKING=false + PFM_RAG_LLM_MAX_TOKENS=1024 behavior
    env_keys = (
        "PFM_RAG_LLM_PROVIDER",
        "PFM_RAG_LLM_API_KEY",
        "PFM_RAG_LLM_MODEL",
        "PFM_RAG_LLM_BASE_URL",
        "PFM_RAG_LLM_TIMEOUT",
        "PFM_RAG_LLM_MAX_RETRIES",
        "PFM_RAG_LLM_STREAMING",
        "PFM_RAG_LLM_ENABLE_THINKING",
        "PFM_RAG_LLM_MAX_TOKENS",
        "OPENAI_API_KEY",
        "OPENAI_BASE_URL",
    )
    saved_env = {k: os.environ.pop(k, None) for k in env_keys}
    orig_chat_openai = langchain_openai.ChatOpenAI
    captured_kwargs: list[dict] = []

    class _FakeChatOpenAI(Runnable):
        def __init__(self, **kwargs):
            super().__init__()
            captured_kwargs.append(dict(kwargs))

        def invoke(self, input, config=None, **kwargs):
            return "ok"

    try:
        langchain_openai.ChatOpenAI = _FakeChatOpenAI  # type: ignore[misc]

        os.environ["PFM_RAG_LLM_BASE_URL"] = "https://example.trycloudflare.com/v1"
        os.environ["PFM_RAG_LLM_ENABLE_THINKING"] = "false"
        os.environ["PFM_RAG_LLM_MAX_TOKENS"] = "1024"

        tunnel_provider = LangChainLLMProvider.from_env(model="unsloth/gemma-4-12B-it-qat-GGUF")
        assert tunnel_provider.use_streaming is True
        assert tunnel_provider.timeout == 120.0
        assert tunnel_provider.max_retries == 0
        assert tunnel_provider.enable_thinking is False
        assert tunnel_provider.max_tokens == 1024
        assert len(captured_kwargs) == 1
        assert captured_kwargs[-1]["timeout"] == 120.0
        assert captured_kwargs[-1]["max_retries"] == 0
        assert captured_kwargs[-1]["max_tokens"] == 1024
        assert captured_kwargs[-1]["extra_body"] == {"chat_template_kwargs": {"enable_thinking": False}}

        # Without base_url (OpenAI cloud): max_retries=1 and NO extra_body even when enable_thinking=false
        os.environ.pop("PFM_RAG_LLM_BASE_URL", None)
        os.environ["OPENAI_API_KEY"] = "sk-test-cloud"
        cloud_provider = LangChainLLMProvider.from_env()
        assert cloud_provider.base_url is None
        assert cloud_provider.max_retries == 1
        assert "extra_body" not in captured_kwargs[-1]
        assert captured_kwargs[-1]["max_tokens"] == 1024
    finally:
        langchain_openai.ChatOpenAI = orig_chat_openai  # type: ignore[misc]
        for k in env_keys:
            os.environ.pop(k, None)
        for k, v in saved_env.items():
            if v is not None:
                os.environ[k] = v


def test_openai_compatible_remote_embedding_batching_and_tunnel_defaults():
    import os
    from types import SimpleNamespace
    from pfm_rag.adapters.providers import OpenAIEmbeddingProvider

    env_keys = (
        "PFM_RAG_EMBEDDING_API_KEY",
        "PFM_RAG_EMBEDDING_MODEL",
        "PFM_RAG_EMBEDDING_BASE_URL",
        "PFM_RAG_EMBEDDING_TIMEOUT",
        "RAG_EMBEDDING_TIMEOUT",
        "PFM_RAG_EMBEDDING_BATCH_SIZE",
        "RAG_EMBEDDING_BATCH_SIZE",
        "OPENAI_API_KEY",
    )
    saved = {k: os.environ.pop(k, None) for k in env_keys}
    try:
        remote = OpenAIEmbeddingProvider(base_url="https://embed-tunnel.trycloudflare.com/v1")
        assert remote.batch_size == 16
        assert remote.timeout == 90.0
        assert remote.max_retries == 0

        cloud = OpenAIEmbeddingProvider(api_key="sk-test-cloud")
        assert cloud.batch_size == 512
        assert cloud.timeout == 35.0
        assert cloud.max_retries == 1

        batch_sizes: list[int] = []

        class _FakeEmbeddings:
            def create(self, input, model):
                batch_sizes.append(len(input))
                return SimpleNamespace(
                    data=[SimpleNamespace(embedding=[float(len(input)), float(i)]) for i, _ in enumerate(input)]
                )

        class _FakeModels:
            def list(self):
                return SimpleNamespace(data=[SimpleNamespace(id="ggml-org/bge-m3-Q8_0-GGUF")])

        remote.client = SimpleNamespace(models=_FakeModels(), embeddings=_FakeEmbeddings())
        texts = [f"Giao dịch số {i}" for i in range(40)]
        embs = remote.embed_batch(texts)
        assert batch_sizes == [16, 16, 8]
        assert len(embs) == 40

        os.environ["PFM_RAG_EMBEDDING_BATCH_SIZE"] = "8"
        os.environ["PFM_RAG_EMBEDDING_TIMEOUT"] = "120"
        custom = OpenAIEmbeddingProvider(base_url="https://embed-tunnel.trycloudflare.com/v1")
        assert custom.batch_size == 8
        assert custom.timeout == 120.0
        assert custom.max_retries == 0
    finally:
        for k in env_keys:
            os.environ.pop(k, None)
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


def test_goal_followup_so_voi_ban_dau_not_misclassified_as_comparison():
    from pfm_rag.adapters.vector import ChromaVectorAdapter

    q_goal = "vậy h tôi sẽ mất bao lâu nữa mới đủ mua pc so với ban đầu, là tháng mấy là đủ"
    norm = VietnameseNormalizer(reference_time=datetime(2026, 12, 20), taxonomy="budgetbot")
    n_goal = norm.normalize(q_goal)
    assert n_goal.advisor_intent == "goal"
    assert n_goal.is_comparative is False
    assert n_goal.intent == "general_advice"
    assert [s.period_key for s in n_goal.temporal_scopes] == ["2026-12"]

    # Deficit multi-turn scenario: prior turn mentioned Food, next turn mentioned PC 30 triệu
    history = [
        {"role": "user", "content": "Tháng 12/2026 tôi ăn uống hết bao nhiêu?"},
        {"role": "assistant", "content": "Tháng 12/2026 bạn chi 500.000 VNĐ cho ăn uống."},
        {"role": "user", "content": "Tôi muốn mua PC 30 triệu"},
        {"role": "assistant", "content": "Bạn đang có mục tiêu mua PC 30.000.000 VNĐ."},
    ]
    emb = MockEmbeddingProvider()
    vec = ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_goal_reg_{id(emb)}")
    good_llm = _EchoLLM(
        "Trong tháng 12/2026 bạn có thu nhập 2.000.000 VNĐ, chi tiêu 2.529.000 VNĐ, "
        "tức đang thâm hụt 529.000 VNĐ nên chưa thể tích lũy cho mục tiêu 30.000.000 VNĐ."
    )
    engine = BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(":memory:"),
        vector_adapter=vec,
        llm_provider=good_llm,
        embedding_provider=emb,
        normalizer=norm,
    )
    uid = "u_goal_def"
    engine.sync_transactions(
        uid,
        [
            Transaction(id="g_inc", user_id=uid, date=datetime(2026, 12, 1), amount=2_000_000.0, category="Income", is_income=True, description="Lương"),
            Transaction(id="g_exp", user_id=uid, date=datetime(2026, 12, 10), amount=2_529_000.0, category="Shopping", description="Chi tiêu tháng 12"),
            Transaction(id="g_prev", user_id=uid, date=datetime(2026, 11, 15), amount=1_044_000.0, category="Food", description="Ăn uống tháng 11"),
        ],
    )

    resp_ok = engine.ask(uid, q_goal, history=history)
    assert resp_ok.execution_trace["target_categories"] == []
    assert resp_ok.execution_trace["is_comparative"] is False
    assert resp_ok.execution_trace["advisor_intent"] == "goal"
    assert resp_ok.metrics["goals"][0]["target_amount"] == 30_000_000.0
    assert resp_ok.metrics["goals"][0]["break_even_monthly_gap"] == 529_000.0
    assert resp_ok.verification_status == "passed"
    assert resp_ok.faithfulness_score == 1.0

    # Hallucinated hypothetical figure (1.000.000 VNĐ/tháng) triggers goal+deficit fallback (NOT MoM comparison)
    engine.llm = _EchoLLM(
        "Nếu bạn giảm chi tiêu để tiết kiệm 1.000.000 VNĐ/tháng thì sẽ đủ mục tiêu 30.000.000 VNĐ."
    )
    resp_fb = engine.ask(uid, q_goal, history=history)
    assert resp_fb.verification_status == "failed"
    assert "30.000.000" in resp_fb.answer
    assert "529.000" in resp_fb.answer
    assert "Chênh lệch:" not in resp_fb.answer

    # Positive-surplus saved goal scenario: 15M income - 10M expense = 5M surplus -> 20M / 5M = 4 months -> 04/2027
    emb_pos = MockEmbeddingProvider()
    vec_pos = ChromaVectorAdapter(embedding_provider=emb_pos, collection_name=f"pfm_goal_pos_{id(emb_pos)}")
    engine_pos = BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(":memory:"),
        vector_adapter=vec_pos,
        llm_provider=MockLLMProvider(),
        embedding_provider=emb_pos,
        normalizer=norm,
        advisor_context_provider=lambda u, m: {
            "goals": [{"id": "goal-pc", "name": "Mua PC", "target_amount": 20_000_000.0, "target_months": 5}]
        },
    )
    uid_pos = "u_goal_pos"
    engine_pos.sync_transactions(
        uid_pos,
        [
            Transaction(id="p_inc", user_id=uid_pos, date=datetime(2026, 12, 1), amount=15_000_000.0, category="Income", is_income=True, description="Lương"),
            Transaction(id="p_exp", user_id=uid_pos, date=datetime(2026, 12, 5), amount=10_000_000.0, category="Utilities", description="Sinh hoạt"),
        ],
    )
    resp_pos = engine_pos.ask(uid_pos, q_goal)
    assert resp_pos.metrics["goals"][0]["months_at_current_pace"] == 4
    assert resp_pos.metrics["goals"][0]["estimated_completion_month"] == "04/2027"


def test_large_list_query_appends_full_markdown_table_without_evidence_box_text():
    """List queries with >50 rows deterministically append the full SQL Markdown table (no duplicate on fallback)."""
    norm = VietnameseNormalizer(reference_time=datetime(2026, 3, 31), taxonomy="budgetbot")
    emb = MockEmbeddingProvider()
    vec = ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_biglist_{id(emb)}")
    uid = "u_biglist"
    txs = [
        Transaction(
            id=f"tx_{i:03d}",
            user_id=uid,
            date=datetime(2026, 3, (i % 28) + 1),
            amount=10_000.0,
            category="Food",
            description=f"Mon an | #{i + 1}",
        )
        for i in range(65)
    ]

    summary_llm = _EchoLLM(
        "Trong tháng 03/2026 bạn có 65 giao dịch chi tiêu với tổng 650.000 VNĐ."
    )
    engine = BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(":memory:"),
        vector_adapter=vec,
        llm_provider=summary_llm,
        embedding_provider=emb,
        normalizer=norm,
    )
    engine.sync_transactions(uid, txs)

    # 1. Normal LLM path on >50 list query: appends full 65-row Markdown table, escapes pipes, no "bảng dẫn chứng"
    resp = engine.ask(uid, "Liệt kê tất cả giao dịch tháng 3/2026")
    assert resp.verification_status == "passed"
    assert len(resp.evidence_transactions) == 65
    assert resp.metrics["total_matched_transactions"] == 65
    assert resp.metrics["displayed_in_reply_count"] == 65
    assert "bảng dẫn chứng" not in resp.answer.lower()
    assert resp.answer.count("### Danh sách đầy đủ 65 giao dịch") == 1
    assert "| 1 |" in resp.answer
    assert "| 65 |" in resp.answer
    assert "\\|" in resp.answer

    # 2. Fallback path on >50 list query: still outputs full 65-row table ONCE (no duplication, no "bảng dẫn chứng")
    engine.llm = _EchoLLM("Tổng chi tiêu là 9.999.999 VNĐ.")
    resp_fb = engine.ask(uid, "Liệt kê tất cả giao dịch tháng 3/2026")
    assert resp_fb.verification_status == "failed"
    assert "bảng dẫn chứng" not in resp_fb.answer.lower()
    assert resp_fb.answer.count("### Danh sách đầy đủ 65 giao dịch") == 1
    assert "| 1 |" in resp_fb.answer
    assert "| 65 |" in resp_fb.answer

    # 3. Normal non-list metric query on the same dataset: does NOT append full transaction table
    engine.llm = summary_llm
    resp_metric = engine.ask(uid, "Tháng 3/2026 tôi chi bao nhiêu?")
    assert "### Danh sách đầy đủ" not in resp_metric.answer
    assert len(resp_metric.evidence_transactions) > 0


if __name__ == "__main__":
    tests = [
        test_vietnamese_normalizer_categories,
        test_vietnamese_normalizer_comparison,
        test_vietnamese_normalizer_dynamic_reference_time,
        test_aggregation_engine,
        test_anomaly_detector,
        test_faithfulness_verifier,
        test_multi_tenant_isolation_and_metadata_persistence,
        test_incremental_sync_preserves_full_month_chunks,
        test_category_correction_cleans_stale_chunk_and_delete_updates,
        test_multi_category_query_and_full_month_anomaly_and_history,
        test_intent_precedence_anomaly_vs_comparison,
        test_anomaly_question_with_tang_dot_bien_runs_detector,
        test_csv_importer_with_bom,
        test_mock_fallback_opt_out,
        test_sqlite_thread_safety,
        test_fastapi_endpoints,
        test_adr0004_targeted_incremental_reindexing,
        test_adr0005_extended_vietnamese_temporal_windows,
        test_adr0008_multi_period_3_month_comparison,
        test_adr0010_deterministic_replacement_fallback_on_hallucination,
        test_adr0011_evaluation_dataset_size_and_exporters,
        test_adr0012_local_sentence_transformer_adapter,
        test_adr0006_postgresql_adapter_contract,
        test_openai_compatible_local_llm_auto_model_and_think_strip,
        test_openai_compatible_remote_embedding_auto_model,
        test_budgetbot_taxonomy_normalizer_vi_and_en,
        test_income_query_returns_overview_and_income_evidence,
        test_budget_caps_context_passes_faithfulness_verification,
        test_reindex_user_and_has_user_chunks,
        test_langchain_llm_provider_lcel_and_think_strip,
        test_langchain_openai_compatible_auto_model_switching,
        test_langchain_gemini_and_ollama_provider_factories,
        test_upgraded_investigative_rag_groups_a_b_c_d,
        test_dual_level_tx_vector_search_feeds_sql_reaggregation,
        test_langchain_streaming_strips_chunked_thoughts_and_tunnel_defaults,
        test_openai_compatible_remote_embedding_batching_and_tunnel_defaults,
        test_goal_followup_so_voi_ban_dau_not_misclassified_as_comparison,
        test_large_list_query_appends_full_markdown_table_without_evidence_box_text,
    ]
    for fn in tests:
        fn()
        print(f"✓ {fn.__name__} passed")
    print(f"\nALL {len(tests)} TESTS PASSED SUCCESSFULLY!")
