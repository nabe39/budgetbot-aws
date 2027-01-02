"""Focused regression tests for cross-audit fixes (security, batch isolation, validation, goals, refund)."""

from datetime import date
import os
import tempfile
import uuid

import pytest
from fastapi.testclient import TestClient

from pfm_rag.verification import FaithfulnessVerifier
from src import advisor, handlers
from src.adapters import user_repository
from src.adapters.receipt_extractor import (
    ExtractedTransactionItem,
    ExtractionPayload,
    normalize_extracted_payload,
)
from src.adapters.storage import LocalStorage
from src.adapters.userstore import SQLiteUserStore
from src.app import app, userstore
from src.auth import create_access_token


def _ensure_test_user_token(user_id: str) -> str:
    """Ensure a DB user row exists for strict JWT auth verification in tests."""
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


def test_a06_upload_batch_returns_partial_on_corrupt_xlsx():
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


def test_b01_predict_requires_jwt_and_uses_user_overrides():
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


def test_aud_03_16_auth_active_check_and_register_validation(monkeypatch):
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
