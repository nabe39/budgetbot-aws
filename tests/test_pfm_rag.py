"""
Unit and Integration Tests for pfm_rag Module.
Covers aggregation, anomaly detection, faithfulness verification, multi-tenant isolation,
category correction/delete sync, hallucination fallback, investigative Q&A groups A-D,
and full Markdown table formatting for large list queries.
"""

from __future__ import annotations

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
            Transaction(id="m1", user_id=uid, date=datetime(2026, 5, 2), amount=65000.0, category="Food", description="Highlands Q1"),
            Transaction(id="m2", user_id=uid, date=datetime(2026, 5, 3), amount=55000.0, category="Food", description="Phuc Long tra dao"),
            Transaction(id="m3", user_id=uid, date=datetime(2026, 5, 6), amount=70000.0, category="Food", description="Katinat"),
            Transaction(id="m4", user_id=uid, date=datetime(2026, 5, 9), amount=90000.0, category="Food", description="Starbucks"),
            Transaction(id="m5", user_id=uid, date=datetime(2026, 5, 10), amount=120000.0, category="Transport", description="GrabBike di lam"),
            Transaction(id="m6", user_id=uid, date=datetime(2026, 5, 12), amount=180000.0, category="Transport", description="GrabCar san bay"),
            Transaction(id="m7", user_id=uid, date=datetime(2026, 5, 13), amount=300000.0, category="Transport", description="Do xang Petrolimex"),
            Transaction(id="m8", user_id=uid, date=datetime(2026, 5, 15), amount=850000.0, category="Transfer", description="Chuyen khoan cho Minh"),
            Transaction(id="m9", user_id=uid, date=datetime(2026, 5, 22), amount=720000.0, category="Food", description="Nha hang Hai san"),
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

    # Group B1: Top 5 largest expenses this quarter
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
    assert dtc["weekend_total"] == (65000.0 + 55000.0 + 90000.0 + 120000.0)
    assert dtc["weekday_total"] == (70000.0 + 180000.0 + 300000.0 + 850000.0 + 720000.0)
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
    assert wi["monthly_target_spend"] == 580000.0
    assert wi["monthly_savings_gain"] == 290000.0
    assert wi["new_monthly_surplus"] == 5290000.0
    assert wi["goal_name"] == "Mua Laptop"
    passed, score, disc = FaithfulnessVerifier.verify(
        "Nếu cắt 50% nhóm cà phê và Grab (580.000 VNĐ/tháng), bạn dư thêm 290.000 VNĐ/tháng, "
        "nâng thặng dư lên 5.290.000 VNĐ/tháng cho mục tiêu 20.000.000 VNĐ.",
        r_whatif.metrics,
        r_whatif.evidence_transactions,
    )
    assert passed is True and score == 1.0, f"Unexpected discrepancies: {disc}"

    # Group D: 3-turn conversational drill-down chain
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
        test_aggregation_engine,
        test_anomaly_detector,
        test_faithfulness_verifier,
        test_multi_tenant_isolation_and_metadata_persistence,
        test_category_correction_cleans_stale_chunk_and_delete_updates,
        test_adr0010_deterministic_replacement_fallback_on_hallucination,
        test_upgraded_investigative_rag_groups_a_b_c_d,
        test_large_list_query_appends_full_markdown_table_without_evidence_box_text,
    ]
    for fn in tests:
        fn()
        print(f"✓ {fn.__name__} passed")
    print(f"\nALL {len(tests)} TESTS PASSED SUCCESSFULLY!")
