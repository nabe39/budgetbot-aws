"""Integration tests verifying pfm_rag wired into BudgetBot FastAPI + userstore."""

from __future__ import annotations

from datetime import datetime, timezone
import uuid

from fastapi.testclient import TestClient

from pfm_rag.adapters.providers import MockEmbeddingProvider, MockLLMProvider
from pfm_rag.adapters.vector import ChromaVectorAdapter
from pfm_rag.engine import BudgetRAGEngine
from pfm_rag.normalizer import VietnameseNormalizer
from src.adapters.userstore import SQLiteUserStore
from src.app import app, rag_service, userstore
from src.rag.db_adapter import BudgetBotDatabaseAdapter
from src.rag.service import BudgetBotRAGService

client = TestClient(app)


def _auth_headers(prefix: str = "rag") -> tuple[dict[str, str], str]:
    uname = f"{prefix}_{uuid.uuid4().hex[:8]}"
    client.post(
        "/register",
        json={"full_name": "RAG Tester", "username": uname, "password": "Password123!"},
    )
    login = client.post("/login", json={"username": uname, "password": "Password123!"})
    assert login.status_code == 200, login.text
    data = login.json()
    return {"Authorization": f"Bearer {data['access_token']}"}, data["user_id"]


def test_upload_crud_chat_and_incremental_sync_flow():
    headers, uid = _auth_headers("flow")

    # 1. Upload CSV across 2026-03 and 2026-04
    csv_bytes = (
        b"date,description,amount\n"
        b"2026-03-05,Highlands Coffee,-150000\n"
        b"2026-03-10,Netflix monthly subscription,-260000\n"
        b"2026-03-25,Salary deposit payroll,20000000\n"
        b"2026-04-05,Highlands Coffee,-200000\n"
        b"2026-04-08,Grab bike,-100000\n"
    )
    up = client.post("/upload", headers=headers, files={"file": ("stmt.csv", csv_bytes, "text/csv")})
    assert up.status_code == 200, up.text
    assert up.json()["rows_inserted"] == 5

    # 2. Ask Vietnamese Food query for 03/2026 -> SQL + evidence + verification
    r_food = client.post("/chat", headers=headers, json={"message": "Tháng 03/2026 tôi chi bao nhiêu tiền ăn uống?"})
    assert r_food.status_code == 200, r_food.text
    d_food = r_food.json()
    assert d_food["metrics"]["total_expense"] == 150000.0
    assert d_food["verification_status"] in ("passed", "corrected", "failed")
    assert len(d_food["evidence_transactions"]) == 1
    assert d_food["evidence_transactions"][0]["amount"] == -150000.0

    # 3. Ask English query with YYYY-MM
    r_en = client.post("/chat", headers=headers, json={"message": "How much did I spend on Subscriptions in 2026-03?"})
    assert r_en.status_code == 200
    assert r_en.json()["metrics"]["total_expense"] == 260000.0

    # 4. Ask Income query
    r_inc = client.post("/chat", headers=headers, json={"message": "Tổng thu nhập tháng 03/2026 của tôi là bao nhiêu?"})
    assert r_inc.status_code == 200
    assert r_inc.json()["metrics"]["total_income"] == 20000000.0
    assert r_inc.json()["evidence_transactions"][0]["category"] == "Income"
    assert r_inc.json()["evidence_transactions"][0]["amount"] == 20000000.0

    # 5. Ask comparative query across two months
    r_cmp = client.post("/chat", headers=headers, json={"message": "So sánh chi tiêu tháng 04/2026 với tháng 03/2026"})
    assert r_cmp.status_code == 200
    assert r_cmp.json()["metrics"]["difference_amount"] == (300000.0 - 410000.0)

    # 6. Create via POST /transactions + verify sync
    c_res = client.post(
        "/transactions",
        headers=headers,
        json={"date": "2026-03-18", "description": "Pho Bo", "amount": -50000.0, "category": "Food"},
    )
    assert c_res.status_code == 201
    created_id = c_res.json()["transaction"]["id"]

    r_food2 = client.post("/chat", headers=headers, json={"message": "Tháng 03/2026 tôi chi bao nhiêu tiền ăn uống?"})
    assert r_food2.json()["metrics"]["total_expense"] == 200000.0

    # 7. Update category & move month via PUT /transactions/{id}
    u_res = client.put(
        f"/transactions/{created_id}",
        headers=headers,
        json={"date": "2026-04-12", "category": "Transport"},
    )
    assert u_res.status_code == 200

    r_food_after_move = client.post("/chat", headers=headers, json={"message": "Tháng 03/2026 tôi chi bao nhiêu tiền ăn uống?"})
    assert r_food_after_move.json()["metrics"]["total_expense"] == 150000.0
    # Category-level Transport includes moved Pho Bo (50k) + Grab bike (100k) = 150k
    r_tr_apr = client.post("/chat", headers=headers, json={"message": "Tháng 04/2026 tôi chi di chuyển hết bao nhiêu?"})
    assert r_tr_apr.json()["metrics"]["total_expense"] == 150000.0
    # Merchant-level Grab filters specifically to Grab bike (100k, 1 trip)
    r_grab_apr = client.post("/chat", headers=headers, json={"message": "Tháng 04/2026 tôi đi grab hết bao nhiêu?"})
    assert r_grab_apr.json()["metrics"]["total_expense"] == 100000.0
    assert r_grab_apr.json()["metrics"]["transaction_count"] == 1

    # 8. Delete via DELETE /transactions/{id}
    d_res = client.delete(f"/transactions/{created_id}", headers=headers)
    assert d_res.status_code == 200
    r_tr_after_del = client.post("/chat", headers=headers, json={"message": "Tháng 04/2026 tôi chi di chuyển hết bao nhiêu?"})
    assert r_tr_after_del.json()["metrics"]["total_expense"] == 100000.0

    # 9. Batch insert & chat/transaction hook
    b_res = client.post(
        "/transactions/batch",
        headers=headers,
        json={
            "transactions": [
                {"date": "2026-03-22", "description": "Lotteria", "amount": -100000.0, "category": "Food"}
            ]
        },
    )
    assert b_res.status_code == 200
    r_food_batch = client.post("/chat", headers=headers, json={"message": "Tháng 03/2026 tôi chi bao nhiêu tiền ăn uống?"})
    assert r_food_batch.json()["metrics"]["total_expense"] == 250000.0

    ct_res = client.post("/chat/transaction", headers=headers, json={"message": "Ăn xôi 50k ngày 2026-03-29"})
    assert ct_res.status_code == 200 and ct_res.json()["status"] == "saved"
    r_food_ct = client.post("/chat", headers=headers, json={"message": "Tháng 03/2026 tôi chi bao nhiêu tiền ăn uống?"})
    assert r_food_ct.json()["metrics"]["total_expense"] == 300000.0


def test_lazy_backfill_caps_coach_anomalies_and_isolation():
    headers_a, uid_a = _auth_headers("userA")
    headers_b, uid_b = _auth_headers("userB")

    now_ym = datetime.now(timezone.utc).strftime("%Y-%m")
    # Insert directly into userstore bypassing API routes to verify lazy backfill
    userstore.add_transaction(uid_a, {"date": f"{now_ym}-02", "description": "Com", "amount": -40000.0, "category": "Food"})
    userstore.add_transaction(uid_a, {"date": f"{now_ym}-03", "description": "Pho", "amount": -45000.0, "category": "Food"})
    userstore.add_transaction(uid_a, {"date": f"{now_ym}-04", "description": "Bun", "amount": -50000.0, "category": "Food"})
    userstore.add_transaction(uid_a, {"date": f"{now_ym}-05", "description": "Party Seafood", "amount": -2500000.0, "category": "Food"})

    client.post("/caps", headers=headers_a, json={"category": "Food", "amount": 2000000.0})

    # User A chat triggers lazy backfill & injects budget_caps
    r_a = client.post("/chat", headers=headers_a, json={"message": "Tháng này tiền ăn uống thế nào?"})
    assert r_a.status_code == 200
    body_a = r_a.json()
    assert body_a["metrics"]["total_expense"] == 2635000.0
    assert body_a["metrics"]["budget_caps"]["Food"]["limit"] == 2000000.0
    assert body_a["metrics"]["budget_caps"]["Food"]["remaining"] == -635000.0

    # User B remains strictly isolated
    r_b = client.post("/chat", headers=headers_b, json={"message": "Tháng này tôi tiêu hết bao nhiêu?"})
    assert r_b.status_code == 200
    assert r_b.json()["metrics"]["total_expense"] == 0.0

    # Anomalies endpoint
    anom_res = client.get(f"/rag/anomalies?period={now_ym}", headers=headers_a)
    assert anom_res.status_code == 200
    anomalies = anom_res.json()["anomalies"]
    assert len(anomalies) >= 1
    assert any(a["description"] == "Party Seafood" for a in anomalies)

    # Coach endpoint returns valid JSON contract + anomalies
    coach_res = client.get("/coach", headers=headers_a)
    assert coach_res.status_code == 200
    coach_body = coach_res.json()
    assert isinstance(coach_body["insights"], list) and len(coach_body["insights"]) >= 1
    assert isinstance(coach_body["suggested_caps"], list)
    assert isinstance(coach_body["chartData"], list)
    assert isinstance(coach_body["anomalies"], list)

    # Explicit reindex endpoint
    reidx_res = client.post("/rag/reindex", headers=headers_a)
    assert reidx_res.status_code == 200
    assert reidx_res.json()["chunks_indexed"] >= 2
    assert rag_service.engine.vector_store.has_user_chunks(uid_a) is True


def test_auto_recovers_from_embedding_dimension_switch(tmp_path):
    """Switching embedding models on an existing ChromaDB dir must auto-reset and reindex cleanly."""
    db_file = str(tmp_path / "dim_switch.db")
    chroma_dir = str(tmp_path / "chroma_persist")
    store = SQLiteUserStore(db_file)
    try:
        uid = "u_dim_switch"
        store.add_transaction(uid, {"date": "2026-04-10", "description": "Com", "amount": -100000.0, "category": "Food"})
        store.add_transaction(uid, {"date": "2026-05-10", "description": "Pho", "amount": -250000.0, "category": "Food"})

        # 1. Index using 384-dim embeddings (e.g. Mock or MiniLM)
        emb_384 = MockEmbeddingProvider(dim=384)
        engine_1 = BudgetRAGEngine(
            db_adapter=BudgetBotDatabaseAdapter(store),
            vector_adapter=ChromaVectorAdapter(
                embedding_provider=emb_384,
                collection_name="budgetbot_dim_test",
                persist_directory=chroma_dir,
            ),
            llm_provider=MockLLMProvider(),
            embedding_provider=emb_384,
            normalizer=VietnameseNormalizer(reference_time=datetime(2026, 5, 31), taxonomy="budgetbot"),
        )
        svc_1 = BudgetBotRAGService(store, engine=engine_1, chroma_dir=chroma_dir)
        assert svc_1.reindex_user(uid) >= 2

        # 2. Reopen the SAME persistent ChromaDB directory with a 768-dim embedding provider
        emb_768 = MockEmbeddingProvider(dim=768)
        engine_2 = BudgetRAGEngine(
            db_adapter=BudgetBotDatabaseAdapter(store),
            vector_adapter=ChromaVectorAdapter(
                embedding_provider=emb_768,
                collection_name="budgetbot_dim_test",
                persist_directory=chroma_dir,
            ),
            llm_provider=MockLLMProvider(),
            embedding_provider=emb_768,
            normalizer=VietnameseNormalizer(reference_time=datetime(2026, 5, 31), taxonomy="budgetbot"),
        )
        svc_2 = BudgetBotRAGService(store, engine=engine_2, chroma_dir=chroma_dir)

        # Comparative query (same path as reported crash) must auto-reset, reindex, and succeed
        res = svc_2.chat(uid, "So sánh chi tiêu tháng 05/2026 với tháng 04/2026")
        assert res["metrics"]["difference_amount"] == 150000.0
        assert res["verification_status"] == "passed"
    finally:
        store.conn.close()


def test_dynamic_suggestions_structured_chat_payload_and_coach_goal_integration():
    """Verify GET /chat/suggestions, structured Web payloads, Mobile backward compat, and Coach->Chat goals/leaks."""
    headers, uid = _auth_headers("coach_rag")
    now_ym = datetime.now(timezone.utc).strftime("%Y-%m")

    # Seed recurring Highlands leaks + Grab + Income + saved goal
    for day in (2, 4, 6, 8):
        userstore.add_transaction(
            uid,
            {"date": f"{now_ym}-{day:02d}", "description": "Highlands Coffee", "amount": -65000.0, "category": "Food"},
        )
    userstore.add_transaction(uid, {"date": f"{now_ym}-05", "description": "GrabBike di lam", "amount": -120000.0, "category": "Transport"})
    userstore.add_transaction(uid, {"date": f"{now_ym}-01", "description": "Luong thang", "amount": 20000000.0, "category": "Income"})

    # Create a saved savings goal via Coach API
    g_res = client.post(
        "/coach/goals",
        headers=headers,
        json={"name": "Mua Laptop", "target_amount": 20000000.0, "target_months": 6},
    )
    assert g_res.status_code == 201, g_res.text

    # 1. Dynamic suggestions endpoint returns 4 personalized VI/EN chips
    sug_vi = client.get("/chat/suggestions?lang=vi", headers=headers)
    assert sug_vi.status_code == 200
    items_vi = sug_vi.json()["suggestions"]
    assert len(items_vi) == 4
    assert any("Highlands" in s["text"] for s in items_vi)
    assert any("Mua Laptop" in s["text"] for s in items_vi)

    sug_en = client.get("/chat/suggestions?lang=en", headers=headers)
    assert sug_en.status_code == 200
    assert len(sug_en.json()["suggestions"]) == 4

    # 2. Chat What-if question reads real goals + forecast + recurring leaks + returns Web UI payloads & Mobile fields
    chat_res = client.post(
        "/chat",
        headers=headers,
        json={
            "message": "Nếu cắt 50% khoản rò rỉ cà phê và Grab thì mỗi tháng dư thêm bao nhiêu, rút ngắn Goal được mấy tháng?",
            "history": [],
        },
    )
    assert chat_res.status_code == 200, chat_res.text
    body = chat_res.json()
    # Mobile backward compatibility fields
    assert isinstance(body["reply"], str) and body["reply"]
    assert isinstance(body["evidence_transactions"], list)
    assert "verification_status" in body and "faithfulness_score" in body
    # New Web structured payloads
    assert isinstance(body["summary_cards"], list) and len(body["summary_cards"]) >= 2
    assert isinstance(body["suggested_actions"], list) and len(body["suggested_actions"]) >= 1
    assert isinstance(body["follow_up_suggestions"], list) and len(body["follow_up_suggestions"]) >= 2
    # Exact What-if & Goal math (Highlands 260k + Grab 120k = 380k -> 50% = 190k)
    assert body["metrics"]["what_if"]["monthly_target_spend"] == 380000.0
    assert body["metrics"]["what_if"]["monthly_savings_gain"] == 190000.0
    assert any(g["name"] == "Mua Laptop" for g in body["metrics"].get("goals", []))

    # 3. Multi-turn follow-up over POST /chat
    follow_res = client.post(
        "/chat",
        headers=headers,
        json={
            "message": "Liệt kê 2 đơn đắt nhất trong đó",
            "history": [
                {"role": "user", "content": "Tháng này tôi tốn bao nhiêu cho cà phê / trà sữa?"},
                {"role": "assistant", "content": "Bạn tốn 260.000 VNĐ cho cà phê."},
            ],
        },
    )
    assert follow_res.status_code == 200
    fbody = follow_res.json()
    assert fbody["metrics"]["top_n"] == 2
    assert fbody["metrics"]["top_n_total"] == 130000.0
