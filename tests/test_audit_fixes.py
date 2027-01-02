"""Focused regression tests for cross-audit fixes (B-01, A-06, B-08, B-06)."""

from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from pfm_rag.verification import FaithfulnessVerifier
from src import handlers
from src.adapters.storage import LocalStorage
from src.auth import create_access_token


def _ensure_test_user_token(user_id: str) -> str:
    """Ensure a DB user row exists for strict JWT auth verification in tests."""
    from src.adapters import user_repository

    if user_repository.get_user_by_id(user_id) is None:
        safe_name = f"audit_{user_id}".replace("-", "_")[:48]
        try:
            user_repository.create_user(
                user_id=user_id,
                username=safe_name,
                full_name="Audit Test User",
                password_hash="not-used-in-synthetic-token",
            )
        except Exception:
            if user_repository.get_user_by_id(user_id) is None:
                raise
    return create_access_token({"sub": user_id})


class _StubAI:
    def categorize(self, description, amount, date):
        return {"category": "Food", "confidence_level": "high", "engine": "stub"}


class _StubStore:
    def lookup_category_override(self, user_id, description):
        return None

    def add_transaction(self, user_id, txn):
        return txn

    def list_transactions(self, user_id, month=None):
        return [
            {
                "id": 1,
                "date": f"{month}-05" if month else "2026-12-05",
                "description": "Lunch",
                "amount": -120000.0,
                "category": "Food",
                "confidence": "high",
            }
        ]


def test_b01_local_storage_blocks_path_traversal(tmp_path):
    store = LocalStorage(str(tmp_path / "uploads"))
    with pytest.raises(ValueError, match="path traversal"):
        store.put("user-1/../../escaped.txt", b"boom")
    with pytest.raises(ValueError, match="path traversal"):
        store.get("../secret.txt")
    assert not (tmp_path / "escaped.txt").exists()


def test_b01_handle_upload_sanitizes_traversal_filename(tmp_path):
    base = tmp_path / "uploads"
    store = LocalStorage(str(base))
    csv_bytes = b"date,description,amount\n2026-12-01,coffee,-25000\n"
    res = handlers.handle_upload(
        user_id="user-1",
        filename="../../evil.csv",
        data=csv_bytes,
        ai_client=_StubAI(),
        storage=store,
        userstore=_StubStore(),
        auto_commit=False,
    )
    assert res["status"] == "COMPLETED"
    stored_path = Path(res["stored_at"].removeprefix("file://")).resolve()
    assert stored_path.is_relative_to(base.resolve())
    assert not (tmp_path / "evil.csv").exists()


def test_a06_handle_upload_isolates_invalid_spreadsheet_files(tmp_path):
    store = LocalStorage(str(tmp_path / "uploads"))
    res_xls = handlers.handle_upload(
        user_id="u1",
        filename="legacy.xls",
        data=b"junk",
        ai_client=_StubAI(),
        storage=store,
        userstore=_StubStore(),
        auto_commit=False,
    )
    assert res_xls["status"] == "FAILED"
    assert res_xls["error"]

    res_corrupt = handlers.handle_upload(
        user_id="u1",
        filename="broken.xlsx",
        data=b"not-a-zip",
        ai_client=_StubAI(),
        storage=store,
        userstore=_StubStore(),
        auto_commit=False,
    )
    assert res_corrupt["status"] == "FAILED"
    assert res_corrupt["error"]


def test_a06_upload_batch_returns_partial_on_corrupt_xlsx():
    from src.app import app

    client = TestClient(app)
    token = _ensure_test_user_token("audit-batch-user")
    headers = {"Authorization": f"Bearer {token}"}
    good_csv = b"date,description,amount\n2026-12-10,coffee,-20000\n"
    bad_xlsx = b"not-a-valid-xlsx"

    resp = client.post(
        "/upload/batch?auto_commit=false",
        headers=headers,
        files=[
            ("files", ("ok.csv", good_csv, "text/csv")),
            ("files", ("bad.xlsx", bad_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
        ],
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "PARTIAL"
    assert body["files_succeeded"] == 1
    assert body["files_failed"] == 1
    assert body["rows_parsed"] == 1


def test_b08_quick_entry_strips_leading_command_verbs_and_parses_compound():
    cases = [
        ("add coffee 20k", "coffee", 20000.0),
        ("thêm cà phê 20k", "cà phê", 20000.0),
        ("ghi nhận ăn trưa 45k", "ăn trưa", 45000.0),
        ("log lunch 50k", "lunch", 50000.0),
        ("mua laptop 15 triệu 500", "mua laptop", 15500000.0),
        ("ăn phở 1tr5", "ăn phở", 1500000.0),
    ]
    for msg, exp_desc, exp_amt in cases:
        parsed = handlers._extract_txn_parts(msg)
        assert parsed["description"] == exp_desc, f"{msg!r} -> {parsed}"
        assert parsed["amount"] == exp_amt, f"{msg!r} -> {parsed}"

    batch = handlers._parse_chat_batch_items("add dinner 50k, coffee 25k")
    assert [(b["description"], b["amount"]) for b in batch] == [("dinner", 50000.0), ("coffee", 25000.0)]


def test_b08_faithfulness_verifier_rejects_1pct_money_drift():
    passed, score, disc = FaithfulnessVerifier.verify(
        "Tổng chi 4.290.000đ",
        {"total_expense": 4250000.0},
        [],
    )
    assert passed is False
    assert score == 0.0
    assert disc

    # Exact amount still passes
    passed_exact, score_exact, disc_exact = FaithfulnessVerifier.verify(
        "Tổng chi 4.250.000đ",
        {"total_expense": 4250000.0},
        [],
    )
    assert passed_exact is True
    assert score_exact == 1.0
    assert disc_exact == []


def test_b06_deterministic_coach_supports_english_lang():
    from src.rag.service import BudgetBotRAGService

    en_out = BudgetBotRAGService._build_deterministic_coach(
        curr_totals={"Food": 1200000.0},
        prev_totals={"Food": 800000.0},
        current_month_str="2026-12",
        prev_month_str="2026-11",
        anomalies=[],
        active_caps={},
        lang="en",
    )
    assert "Top spending category: Food" in en_out["insights"][0]["title"]
    assert "Spending increased vs. last month" in en_out["insights"][1]["title"]
    assert en_out["suggested_caps"]
    assert "Current spending is" in en_out["suggested_caps"][0]["reason"]

    vi_out = BudgetBotRAGService._build_deterministic_coach(
        curr_totals={"Food": 1200000.0},
        prev_totals={"Food": 800000.0},
        current_month_str="2026-12",
        prev_month_str="2026-11",
        anomalies=[],
        active_caps={},
        lang="vi",
    )
    assert "Danh mục chi lớn nhất: Food" in vi_out["insights"][0]["title"]


def test_b04_nlp_regex_disambiguation():
    from src.nlp.predictor import predict_transaction

    assert predict_transaction("Nha thuoc An Khang thuc pham chuc nang", -250000)["category"] == "Health"

    grab_food = predict_transaction("grab food", -50000)
    assert grab_food["category"] == "Food"
    assert grab_food["confidence_level"] == "high"

    savings_interest = predict_transaction("Tien lai tien gui tiet kiem ky han 6 thang", 150000)
    assert savings_interest["category"] == "Income"
    assert savings_interest["confidence_level"] == "high"

    winmart = predict_transaction("WinMart+ Pham Ngoc Thach mua thuc pham", -200000)
    assert winmart["category"] == "Shopping"


def test_b05_caps_validate_positive_amount(monkeypatch, tmp_path):
    from src.adapters import caps as caps_store
    from src.app import app

    monkeypatch.setattr("src.adapters.caps.config", type("C", (), {
        "userstore_backend": "sqlite",
        "userstore_postgres_url": "",
        "userstore_sqlite_path": str(tmp_path / "caps.db"),
    })())

    with pytest.raises(ValueError, match="greater than 0"):
        caps_store.set_cap("u1", "Food", 0)
    with pytest.raises(ValueError, match="greater than 0"):
        caps_store.set_cap("u1", "Food", -10)

    client = TestClient(app)
    token = _ensure_test_user_token("audit-caps-user")
    headers = {"Authorization": f"Bearer {token}"}

    assert client.post("/caps", headers=headers, json={"category": "Food", "amount": 0}).status_code == 422
    assert client.post("/caps", headers=headers, json={"category": "Food", "amount": -50000}).status_code == 422
    ok = client.post("/caps", headers=headers, json={"category": "Food", "amount": 500000})
    assert ok.status_code == 200
    assert ok.json()["caps"]["Food"] == 500000.0


def test_b01_predict_requires_jwt_and_uses_user_overrides():
    from src.app import app, userstore

    client = TestClient(app)
    assert client.post("/predict", json={"description": "coffee", "amount": -25000}).status_code == 401
    assert client.post("/predict/batch", json={"items": [{"description": "coffee"}]}).status_code == 401

    uid = "predict-override-user"
    headers = {"Authorization": f"Bearer {_ensure_test_user_token(uid)}"}

    userstore.save_category_override(
        user_id=uid,
        description="quan quen bi mat",
        corrected_category="Entertainment",
        original_category="Other",
    )
    resp = client.post("/predict", json={"description": "quan quen bi mat 99k", "amount": -99000}, headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["category"] == "Entertainment"
    assert body["engine"] == "user_memory"
    assert body["confidence_level"] == "high"

    batch_resp = client.post(
        "/predict/batch",
        json={"items": [{"description": "quan quen bi mat 50k"}, {"description": "GrabBike di lam"}]},
        headers=headers,
    )
    assert batch_resp.status_code == 200
    preds = batch_resp.json()["predictions"]
    assert preds[0]["category"] == "Entertainment"
    assert preds[0]["engine"] == "user_memory"
    assert preds[1]["category"] == "Transport"


def test_a02_nlp_llm_fallback_default_disabled(monkeypatch):
    import importlib
    import src.config as cfg_mod

    monkeypatch.delenv("NLP_LLM_LOW_CONF_FALLBACK", raising=False)
    monkeypatch.setattr("dotenv.load_dotenv", lambda *a, **kw: False)
    reloaded = importlib.reload(cfg_mod)
    try:
        assert reloaded.config.nlp_llm_low_conf_fallback is False
    finally:
        importlib.reload(cfg_mod)


def test_b04_chat_edit_preserves_positive_two_way_transfer_sign():
    import uuid
    from src.app import app

    client = TestClient(app)
    uid = f"chat-sign-{uuid.uuid4().hex[:8]}"
    headers = {"Authorization": f"Bearer {_ensure_test_user_token(uid)}"}

    r_add = client.post("/chat/transaction", json={"message": "vay Nghĩa 500k"}, headers=headers)
    assert r_add.status_code == 200
    assert r_add.json()["status"] == "saved"
    assert r_add.json()["transaction"]["category"] == "Transfer"
    assert r_add.json()["transaction"]["amount"] == 500000.0

    r_edit = client.post(
        "/chat/transaction",
        json={"message": "sửa giao dịch vay Nghĩa 500k thành 600k"},
        headers=headers,
    )
    assert r_edit.status_code == 200
    data = r_edit.json()
    assert data["status"] == "updated"
    assert data["transaction"]["category"] == "Transfer"
    assert data["transaction"]["amount"] == 600000.0


def test_b07_local_ai_coach_supports_english():
    import json
    from src.adapters.ai import LocalAI

    store = _StubStore()
    en_raw = LocalAI().chat(
        "coach-en-user",
        "Analyze the user's financial data.\nRespond in English for all user-facing strings.",
        store,
    )
    en_data = json.loads(en_raw)
    assert en_data["insights"]
    assert "Ready to track your finances" in en_data["insights"][0]["title"]
    assert en_data["suggested_caps"]
    assert "Spent " in en_data["suggested_caps"][0]["reason"]


def test_aud_01_pg_rag_adapter_get_transactions_signature():
    import inspect
    from pfm_rag.adapters.db import PostgreSQLDatabaseAdapter

    params = inspect.signature(PostgreSQLDatabaseAdapter.get_transactions).parameters
    for name in ("excluded_categories", "excluded_keywords", "weekdays"):
        assert name in params


def test_aud_02_statement_parser_edge_cases():
    from src.adapters.statement_parser import (
        detect_header_and_extract_rows,
        normalize_date,
        parse_vietnamese_amount,
    )

    assert normalize_date("2026-02-31") is None
    assert normalize_date("31/02/2026") is None
    assert normalize_date("2026-02-28") == "2026-02-28"
    assert parse_vietnamese_amount("VND -150.000") == -150000.0
    assert parse_vietnamese_amount("đ -50.000") == -50000.0

    rows = [
        ["No.", "Ngày giao dịch", "Nội dung", "Số tiền"],
        ["1", "10/05/2026", "Thanh toán phí kế toán", "-200.000"],
        ["2", "11/05/2026", "Giao dịch 0đ", "0"],
        ["Tổng cộng", "", "", "-200.000"],
        ["3", "31/02/2026", "Ngày sai", "-50.000"],
    ]
    parsed = detect_header_and_extract_rows(rows)
    assert len(parsed) == 1
    assert parsed[0]["date"] == "2026-05-10"
    assert parsed[0]["amount"] == -200000.0
    assert "kế toán" in parsed[0]["description"]


def test_aud_03_16_auth_active_check_and_register_validation(monkeypatch):
    import uuid
    from src.app import app
    from src.adapters import user_repository

    client = TestClient(app)

    r_empty = client.post(
        "/register",
        json={"full_name": "   ", "username": f"u_emp_{uuid.uuid4().hex[:6]}", "password": "password123"},
    )
    assert r_empty.status_code == 400

    r_short = client.post(
        "/register",
        json={"full_name": "Test User", "username": f"u_sht_{uuid.uuid4().hex[:6]}", "password": "123"},
    )
    assert r_short.status_code == 400

    uname = f"u_inact_{uuid.uuid4().hex[:6]}"
    r_ok = client.post(
        "/register",
        json={"full_name": "Active User", "username": uname, "password": "password123"},
    )
    assert r_ok.status_code == 200
    uid = r_ok.json()["user_id"]

    r_dup = client.post(
        "/register",
        json={"full_name": "Dup User", "username": uname, "password": "password123"},
    )
    assert r_dup.status_code == 409

    # Simulate deactivated account
    orig_by_name = user_repository.get_user_by_username
    orig_by_id = user_repository.get_user_by_id

    def _fake_by_name(u):
        rec = orig_by_name(u)
        if rec and rec["id"] == uid:
            rec = {**rec, "is_active": False}
        return rec

    def _fake_by_id(i):
        rec = orig_by_id(i)
        if rec and rec["id"] == uid:
            rec = {**rec, "is_active": False}
        return rec

    monkeypatch.setattr(user_repository, "get_user_by_username", _fake_by_name)
    monkeypatch.setattr(user_repository, "get_user_by_id", _fake_by_id)

    r_login = client.post("/login", json={"username": uname, "password": "password123"})
    assert r_login.status_code == 403

    tok = create_access_token({"sub": uid})
    r_prof = client.get("/profile", headers={"Authorization": f"Bearer {tok}"})
    assert r_prof.status_code == 403


def test_aud_04_validation_sign_norm_and_atomic_batch():
    import uuid
    import pytest
    from src.app import app

    client = TestClient(app)
    uid = f"aud04-{uuid.uuid4().hex[:8]}"
    headers = {"Authorization": f"Bearer {_ensure_test_user_token(uid)}"}

    assert client.post("/transactions", headers=headers, json={"date": "2026-02-31", "description": "Bad", "amount": -1000, "category": "Food"}).status_code == 422
    assert client.post("/transactions", headers=headers, json={"date": "2026-05-01", "description": "Zero", "amount": 0, "category": "Food"}).status_code == 422
    assert client.post("/transactions", headers=headers, json={"date": "2026-05-01", "description": "BadCat", "amount": -1000, "category": "Crypto"}).status_code == 422

    # Sign normalization: positive Food -> stored as negative
    r_food = client.post("/transactions", headers=headers, json={"date": "2026-05-01", "description": "Pho", "amount": 50000, "category": "Food"})
    assert r_food.status_code == 201
    assert r_food.json()["transaction"]["amount"] == -50000.0

    # Atomic batch rollback check on SQLiteUserStore
    from src.adapters.userstore import SQLiteUserStore
    import tempfile, os

    with tempfile.TemporaryDirectory() as td:
        store = SQLiteUserStore(os.path.join(td, "atomic.db"))
        try:
            with pytest.raises(ValueError):
                store.add_transactions_batch(
                    uid,
                    [
                        {"date": "2026-05-01", "description": "OK", "amount": -10000, "category": "Food"},
                        {"date": "2026-05-02", "description": "BAD", "amount": "not-a-number", "category": "Food"},
                    ],
                )
            assert store.count_transactions(uid) == 0
        finally:
            store.close()


def test_aud_11_24_goal_deficit_and_last_day_safe_daily():
    from datetime import date
    from src import advisor

    plan = advisor.plan_savings_goal(
        name="Emergency Fund",
        target_amount=15_000_000.0,
        target_months=5,
        baseline={"avg_income": 8_000_000.0, "avg_expense": 10_000_000.0, "avg_by_category": {"Shopping": 2_000_000.0}},
        caps={},
    )
    assert plan["current_surplus"] == -2_000_000.0
    assert plan["break_even_gap"] == 2_000_000.0
    assert plan["monthly_gap"] == 5_000_000.0

    class _OneTxnStore:
        def list_transactions(self, user_id, month=None):
            if month == "2026-05":
                return [{"date": "2026-05-10", "description": "Food", "amount": -400_000.0, "category": "Food"}]
            return []

    fc = advisor.build_forecast(
        user_id="u_last",
        userstore=_OneTxnStore(),
        caps={"Food": 1_000_000.0},
        month="2026-05",
        today=date(2026, 5, 31),
    )
    assert fc["days_remaining"] == 0
    assert fc["cap_forecasts"][0]["safe_daily_allowance"] == 600_000.0


def test_aud_14_refund_and_bank_transfer_inflow(tmp_path):
    from src.adapters.receipt_extractor import ExtractedTransactionItem, ExtractionPayload, normalize_extracted_payload

    payload = ExtractionPayload(
        doc_type="bank_transfer",
        transactions=[
            ExtractedTransactionItem(
                date="2026-05-12",
                description="Nhan tien tu Minh",
                amount=500000,
                suggested_category="Transfer",
            )
        ],
    )
    norm = normalize_extracted_payload(payload)
    assert len(norm) == 1
    assert norm[0]["amount"] == 500000.0

    class _RefundAI:
        def categorize(self, desc, amt, dt):
            return {"category": "Shopping", "confidence": "high", "confidence_level": "high", "engine": "stub"}

    store = _StubStore()
    res = handlers.handle_upload(
        user_id="u_ref",
        filename="refund.csv",
        data=b"date,description,amount\n2026-05-12,Shopee refund,200000\n",
        ai_client=_RefundAI(),
        storage=LocalStorage(str(tmp_path / "uploads")),
        userstore=store,
        auto_commit=False,
    )
    assert res["status"] == "COMPLETED"
    tx = res["all_transactions"][0]
    assert tx["amount"] == 200000.0
    assert tx["confidence"] == "low"


def test_aud_17_22_23_plain_amount_csv_sign_and_upload_limit():
    from pfm_rag.ingestion.csv_importer import BankCSVImporter
    from src.app import app
    from src.config import config

    parts = handlers._extract_txn_parts("Mua 2 cái áo 150000")
    assert parts["amount"] == 150000.0
    assert parts["description"] == "Mua 2 cái áo"

    csv_text = "date,description,amount,category\n2026-05-01,Salary,25000000,Income\n2026-05-02,Lunch,-50000,Food\n"
    txs = BankCSVImporter.parse_csv(csv_text, user_id="u_signed")
    assert len(txs) == 2
    assert txs[0].is_income is True and txs[0].amount == 25000000.0
    assert txs[1].is_income is False and txs[1].amount == 50000.0

    client = TestClient(app)
    headers = {"Authorization": f"Bearer {_ensure_test_user_token('u_bigfile')}"}
    oversized = b"x" * (max(1, config.upload_max_file_mb) * 1024 * 1024 + 10)
    r_big = client.post(
        "/upload?auto_commit=false",
        headers=headers,
        files={"file": ("big.csv", oversized, "text/csv")},
    )
    assert r_big.status_code == 413


def test_aud_08_ambiguous_chat_edit_per_candidate_updates():
    class _TwoLunchStore:
        def __init__(self):
            self.rows = [
                {"id": 101, "date": "2026-05-10", "description": "Ăn trưa", "amount": -45000.0, "category": "Food", "confidence": "high"},
                {"id": 102, "date": "2026-05-11", "description": "Ăn trưa", "amount": -120000.0, "category": "Food", "confidence": "high"},
            ]

        def list_transactions(self, user_id, month=None):
            return list(self.rows)

    res = handlers.handle_chat_transaction(
        user_id="u_amb",
        message="đổi danh mục ăn trưa thành Entertainment",
        ai_client=_StubAI(),
        userstore=_TwoLunchStore(),
    )
    assert res["status"] == "ambiguous"
    assert res["action"] == "edit"
    # Top-level updates must NOT leak candidate 1's amount
    assert "amount" not in res["updates"]
    assert res["updates"]["category"] == "Entertainment"
    by_id = {c["id"]: c["resolved_updates"] for c in res["candidates"]}
    assert by_id[101]["amount"] == -45000.0
    assert by_id[102]["amount"] == -120000.0
    assert by_id[101]["category"] == "Entertainment"
    assert by_id[102]["category"] == "Entertainment"


def test_aud_09_handle_summary_year_scoped_trends_and_available_months():
    class _MultiYearStore:
        def __init__(self):
            self.rows = [
                {"id": i + 1, "date": f"2025-{m:02d}-10", "description": "Food 25", "amount": -100000.0, "category": "Food"}
                for i, m in enumerate(range(1, 13))
            ] + [
                {"id": 20 + i, "date": f"2026-{m:02d}-10", "description": "Food 26", "amount": -200000.0, "category": "Food"}
                for i, m in enumerate(range(1, 7))
            ]

        def summary(self, user_id, month=None):
            matched = [r for r in self.rows if not month or r["date"].startswith(month)]
            total = sum(r["amount"] for r in matched)
            return {"Food": {"total": total, "count": len(matched)}} if matched else {}

        def list_transactions(self, user_id, month=None):
            return [r for r in self.rows if not month or r["date"].startswith(month)]

    s_2025 = handlers.handle_summary("u_yr", "2025", _MultiYearStore())
    assert len(s_2025["available_months"]) == 18
    assert s_2025["available_months"][0] == "2025-01"
    assert s_2025["available_months"][-1] == "2026-06"
    assert len(s_2025["monthly_trends"]) == 12
    assert all(item["month"].startswith("2025-") for item in s_2025["monthly_trends"])


def test_aud_12_suggested_cap_vn_format_and_category_correction_is_income():
    from datetime import datetime
    from pfm_rag.adapters.db import SQLiteDatabaseAdapter
    from pfm_rag.adapters.providers import MockEmbeddingProvider, MockLLMProvider
    from pfm_rag.adapters.vector import ChromaVectorAdapter
    from pfm_rag.engine import BudgetRAGEngine
    from pfm_rag.schema import Transaction
    from src.rag.service import SuggestedCapModel

    cap = SuggestedCapModel(category="Food", suggested_cap="2.000.000 VNĐ", reason="Giảm 10%")
    assert cap.suggested_cap == 2_000_000.0

    emb = MockEmbeddingProvider()
    vec = ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_aud12_{id(emb)}")
    db = SQLiteDatabaseAdapter(":memory:")
    engine = BudgetRAGEngine(
        db_adapter=db,
        vector_adapter=vec,
        llm_provider=MockLLMProvider(),
        embedding_provider=emb,
    )
    uid = "u_aud12"
    engine.sync_transactions(
        uid,
        [Transaction(id="t1", user_id=uid, date=datetime(2026, 5, 10), amount=5_000_000.0, category="Other", description="Bonus", is_income=False)],
    )
    assert engine.handle_category_correction(uid, "t1", "Income") is True
    updated = db.get_transaction(uid, "t1")
    assert updated is not None
    assert updated.category == "Income"
    assert updated.is_income is True


def test_aud_15_fallback_faithfulness_and_year_prefilter():
    from datetime import datetime
    from pfm_rag.adapters.db import SQLiteDatabaseAdapter
    from pfm_rag.adapters.providers import LLMProvider, MockEmbeddingProvider
    from pfm_rag.adapters.vector import ChromaVectorAdapter
    from pfm_rag.engine import BudgetRAGEngine
    from pfm_rag.normalizer import VietnameseNormalizer
    from pfm_rag.schema import Transaction

    class _BadLLM(LLMProvider):
        def generate(self, prompt: str, system_prompt=None) -> str:
            return "Tổng chi tiêu là 99.999.999 VNĐ."

    emb = MockEmbeddingProvider()
    vec = ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_aud15_{id(emb)}")
    engine = BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(":memory:"),
        vector_adapter=vec,
        llm_provider=_BadLLM(),
        embedding_provider=emb,
        normalizer=VietnameseNormalizer(reference_time=datetime(2026, 5, 31), taxonomy="budgetbot"),
    )
    uid = "u_aud15"
    engine.sync_transactions(
        uid,
        [Transaction(id="y1", user_id=uid, date=datetime(2026, 3, 15), amount=300_000.0, category="Food", description="Bún bò")],
    )
    resp = engine.ask(uid, "liệt kê tất cả giao dịch năm 2026")
    assert resp.verification_status == "failed"
    assert resp.faithfulness_score == 1.0
    assert "draft_faithfulness_score" in resp.execution_trace
    filter_action = next((a for a in resp.suggested_actions if a["type"] == "filter_transactions"), None)
    assert filter_action is not None
    assert filter_action["payload"].get("year") == "2026"


def test_aud_10_coach_sync_anomaly_transfer_and_local_ai_word_boundary():
    from datetime import datetime
    import json
    from pfm_rag.anomaly import AnomalyDetector
    from pfm_rag.adapters.db import SQLiteDatabaseAdapter
    from pfm_rag.adapters.providers import LLMProvider, MockEmbeddingProvider
    from pfm_rag.adapters.vector import ChromaVectorAdapter
    from pfm_rag.engine import BudgetRAGEngine
    from pfm_rag.schema import Transaction
    from src.adapters.ai import LocalAI
    from src.rag.service import BudgetBotRAGService

    # 1. AnomalyDetector must exclude Transfer transactions
    det = AnomalyDetector()
    txs = [
        Transaction(id="tr1", user_id="u1", date=datetime(2026, 5, 1), amount=100_000.0, category="Transfer", description="CK A"),
        Transaction(id="tr2", user_id="u1", date=datetime(2026, 5, 2), amount=100_000.0, category="Transfer", description="CK B"),
        Transaction(id="tr3", user_id="u1", date=datetime(2026, 5, 3), amount=5_000_000.0, category="Transfer", description="CK lon"),
    ]
    assert det.detect_anomalies(txs) == []

    # 2. BudgetBotRAGService.generate_coach_insights passes income, forecast, recurring_leaks, goals to live LLM
    captured = {}

    class _CapLLM(LLMProvider):
        def generate(self, prompt: str, system_prompt=None) -> str:
            captured["prompt"] = prompt
            return json.dumps({"insights": [{"title": "OK", "description": "Sync ok", "type": "neutral", "actionable_steps": []}], "suggested_caps": []})

    emb = MockEmbeddingProvider()
    vec = ChromaVectorAdapter(embedding_provider=emb, collection_name=f"pfm_aud10_{id(emb)}")
    engine = BudgetRAGEngine(
        db_adapter=SQLiteDatabaseAdapter(":memory:"),
        vector_adapter=vec,
        llm_provider=_CapLLM(),
        embedding_provider=emb,
    )
    svc = BudgetBotRAGService(userstore=_StubStore(), engine=engine, chroma_dir=":memory:", allow_mock=True)
    svc.generate_coach_insights(
        user_id="u1",
        curr_totals={"Food": 2_000_000.0},
        prev_totals={"Food": 1_000_000.0},
        current_month_str="2026-05",
        prev_month_str="2026-04",
        curr_income=10_000_000.0,
        forecast={
            "current_income": 10_000_000.0,
            "projected_expense": 12_000_000.0,
            "projected_net": -2_000_000.0,
            "cap_forecasts": [],
            "recurring_leaks": [{"pattern": "Highlands Coffee", "count": 4, "total_amount": 260_000.0}],
            "anomalies": [],
        },
        goals=[{"name": "Mua PC", "target_amount": 20_000_000.0, "target_months": 6}],
    )
    p = captured["prompt"]
    assert "Income (VND): 10000000.0" in p
    assert "Projected Net (VND): -2000000.0" in p
    assert "Highlands Coffee" in p
    assert "Mua PC" in p

    # 3. LocalAI.chat word-boundary checks
    class _CatStore:
        def summary(self, user_id, month=None):
            return {"Transport": {"total": -150_000.0, "count": 1}, "Food": {"total": -50_000.0, "count": 1}}

        def list_transactions(self, user_id, month=None):
            return [{"id": 1, "date": "2026-05-01", "description": "Đổ xăng", "amount": -150_000.0, "category": "Transport"}]

    reply_xang = LocalAI().chat("u1", "Chi tiêu tiền xăng tháng này tăng bao nhiêu?", _CatStore())
    assert "Transport" in reply_xang
    assert "Food" not in reply_xang

    reply_xem = LocalAI().chat("u1", "Cho tôi xem tổng chi tiêu", _CatStore())
    assert "Transport" in reply_xem and "Food" in reply_xem
    assert "Báo cáo chi tiêu: Transport" not in reply_xem

    reply_nhap = LocalAI().chat("u1", "Hướng dẫn nhập sao kê chi tiêu", _CatStore())
    assert "Tổng Thu Nhập" not in reply_nhap


def test_c03_chat_transaction_transfer_direction_and_description():
    import uuid
    from src.app import app

    assert handlers._extract_txn_parts("chuyển khoản 500k")["description"] == "chuyển khoản"
    assert handlers._extract_txn_parts("chuyển  khoản 500k")["description"] == "chuyển khoản"
    assert handlers._extract_txn_parts("thêm khoản ăn trưa 50k")["description"] == "ăn trưa"

    client = TestClient(app)
    uid = f"c03-{uuid.uuid4().hex[:8]}"
    headers = {"Authorization": f"Bearer {_ensure_test_user_token(uid)}"}

    r_ck = client.post("/chat/transaction", json={"message": "chuyển khoản 500k"}, headers=headers)
    assert r_ck.status_code == 200
    d_ck = r_ck.json()
    assert d_ck["status"] == "clarify_direction", d_ck
    assert d_ck["draft"]["description"] == "chuyển khoản"
    assert d_ck["draft"]["inflow_category"] == "Income"
    assert d_ck["draft"]["outflow_category"] == "Transfer"

    r_ct = client.post("/chat/transaction", json={"message": "chuyển tiền 500k"}, headers=headers)
    assert r_ct.status_code == 200
    d_ct = r_ct.json()
    assert d_ct["status"] == "clarify_direction", d_ct
    assert d_ct["draft"]["description"] == "chuyển tiền"

    r_pos = client.post("/chat/transaction", json={"message": "+500k chuyển tiền"}, headers=headers)
    assert r_pos.status_code == 200
    d_pos = r_pos.json()
    assert d_pos["status"] == "saved", d_pos
    assert d_pos["transaction"]["category"] == "Income"
    assert d_pos["transaction"]["amount"] == 500000.0

    r_neg = client.post("/chat/transaction", json={"message": "-500k chuyển khoản"}, headers=headers)
    assert r_neg.status_code == 200
    d_neg = r_neg.json()
    assert d_neg["status"] == "saved", d_neg
    assert d_neg["transaction"]["category"] == "Transfer"
    assert d_neg["transaction"]["amount"] == -500000.0





