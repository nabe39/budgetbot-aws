"""Focused regression tests for cross-audit fixes (B-01, A-06, B-08, B-06)."""

from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from pfm_rag.verification import FaithfulnessVerifier
from src import handlers
from src.adapters.storage import LocalStorage
from src.auth import create_access_token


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
    token = create_access_token({"sub": "audit-batch-user"})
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
    token = create_access_token({"sub": "audit-caps-user"})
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
    headers = {"Authorization": f"Bearer {create_access_token({'sub': uid})}"}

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
    headers = {"Authorization": f"Bearer {create_access_token({'sub': uid})}"}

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


