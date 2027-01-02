"""Unit tests for NLP Transaction Predictor interface (KAN-16 / FR-10)."""
import datetime
import uuid
import pytest
from fastapi.testclient import TestClient

from src.app import app
from src.handlers import _extract_txn_parts
from src.nlp.predictor import predict_transaction


def _ensure_test_user_token(user_id: str) -> str:
    """Ensure a DB user row exists for strict JWT auth verification in tests."""
    from src.adapters import user_repository
    from src.auth import create_access_token

    if user_repository.get_user_by_id(user_id) is None:
        safe_name = f"nlp_{user_id}".replace("-", "_")[:48]
        try:
            user_repository.create_user(
                user_id=user_id,
                username=safe_name,
                full_name="NLP Test User",
                password_hash="not-used-in-synthetic-token",
            )
        except Exception:
            if user_repository.get_user_by_id(user_id) is None:
                raise
    return create_access_token({"sub": user_id})


class TestPredictTransactionInterface:
    def test_predict_standard_categories(self):
        """Verify standard Vietnamese banking queries are classified into expected categories."""
        samples = [
            ("Thanh toan tien dien EVN thang 05", "Utilities"),
            ("GrabBike di lam tu nha den cty", "Transport"),
            ("Highlands Coffee Nguyen Trai mua ca phe", "Food"),
            ("Shopee VN don hang ao khoac", "Shopping"),
            ("Tiem thuoc Long Chau mua thuoc cam", "Health"),
            ("Ve xem phim CGV Cinemas", "Entertainment"),
            ("Netflix monthly subscription Standard", "Subscriptions"),
            ("Nhan luong thang 05 cong ty FPT", "Income"),
            ("Chuyen tien tra phong tro thang 05", "Utilities"),
            ("Chuyen khoan den Nguyen Van A", "Transfer"),
        ]

        for desc, expected_cat in samples:
            res = predict_transaction(desc)
            assert "category" in res
            assert "confidence" in res
            assert "confidence_level" in res
            assert "engine" in res
            assert res["confidence_level"] in ("high", "medium", "low")
            assert 0.0 <= res["confidence"] <= 1.0
            assert res["category"] == expected_cat


class TestFastAPIPredictIntegration:
    @pytest.fixture
    def test_client(self):
        return TestClient(app)

    def test_fastapi_predict_endpoint(self, test_client):
        """Verify POST /predict returns correct schema and predictions."""
        headers = {"Authorization": f"Bearer {_ensure_test_user_token('test-predict-user')}"}
        response = test_client.post(
            "/predict",
            json={"description": "Highlands Coffee Landmark 81", "amount": -65000},
            headers=headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert "category" in data
        assert "confidence" in data
        assert "confidence_level" in data
        assert data["category"] == "Food"
        assert data["confidence_level"] in ("high", "medium", "low")

    def test_chat_transaction_slang_parsing(self, test_client):
        """Verify _parse_chat_txn via POST /chat/transaction handles Vietnamese slang amounts and categories."""
        token = _ensure_test_user_token("test-user-001")
        headers = {"Authorization": f"Bearer {token}"}

        cases = [
            ("ăn trưa 50k", -50000.0, "Food"),
            ("mua áo Zara 5 củ", -5000000.0, "Shopping"),
            ("tiền điện 1.2 triệu", -1200000.0, "Utilities"),
        ]
        for msg, exp_amt, exp_cat in cases:
            resp = test_client.post("/chat/transaction", json={"message": msg}, headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "saved"
            txn = data["transaction"]
            assert txn["amount"] == exp_amt
            assert txn["category"] == exp_cat

    def test_chat_transaction_edit_and_delete(self, test_client):
        """Verify POST /chat/transaction supports editing and deleting transactions in natural language."""
        uid = f"chat-crud-{uuid.uuid4().hex[:8]}"
        token = _ensure_test_user_token(uid)
        headers = {"Authorization": f"Bearer {token}"}

        # 1. Add two transactions
        r1 = test_client.post("/chat/transaction", json={"message": "ăn xôi 50k ngày 27-11-2026"}, headers=headers)
        assert r1.status_code == 200
        assert r1.json()["status"] == "saved"
        assert r1.json()["transaction"]["date"] == "2026-11-27"
        assert r1.json()["transaction"]["amount"] == -50000.0

        r2 = test_client.post("/chat/transaction", json={"message": "ăn xôi 30k ngày 26-11-2026"}, headers=headers)
        assert r2.status_code == 200
        assert r2.json()["status"] == "saved"

        # 2. Ambiguous delete when omitting date & amount across two distinct "ăn xôi" txns
        r_amb = test_client.post("/chat/transaction", json={"message": "xoá giao dịch ăn xôi"}, headers=headers)
        assert r_amb.status_code == 200
        assert r_amb.json()["status"] == "ambiguous"
        assert len(r_amb.json()["candidates"]) == 2

        # 3. Specific edit: change "ăn xôi 50k ngày 27-11-2026" -> "ăn phở 60k"
        r_edit = test_client.post(
            "/chat/transaction",
            json={"message": "đổi giao dịch ăn xôi 50k ngày 27-11-2026 thành ăn phở 60k"},
            headers=headers,
        )
        assert r_edit.status_code == 200
        ed = r_edit.json()
        assert ed["status"] == "updated"
        assert ed["transaction"]["description"] == "ăn phở"
        assert ed["transaction"]["amount"] == -60000.0
        assert ed["transaction"]["category"] == "Food"

        # 4. Change category only
        r_cat = test_client.post(
            "/chat/transaction",
            json={"message": "đổi danh mục giao dịch ăn phở sang Mua sắm"},
            headers=headers,
        )
        assert r_cat.status_code == 200
        assert r_cat.json()["status"] == "updated"
        assert r_cat.json()["transaction"]["category"] == "Shopping"

        # 5. Specific delete: "xoá giao dịch ăn phở 60k ngày 27-11-2026"
        r_del = test_client.post(
            "/chat/transaction",
            json={"message": "xoá giao dịch ăn phở 60k ngày 27-11-2026"},
            headers=headers,
        )
        assert r_del.status_code == 200
        assert r_del.json()["status"] == "deleted"

        # Verify only the 30k transaction remains
        txns = test_client.get("/transactions", headers=headers).json()["transactions"]
        assert len(txns) == 1
        assert txns[0]["amount"] == -30000.0

    def test_income_gift_debt_repayment_and_direction_clarification(self, test_client):
        """Verify gifted money and debt repayment received map to Income(+), while ambiguous phrases ask."""
        uid = f"chat-dir-{uuid.uuid4().hex[:8]}"
        token = _ensure_test_user_token(uid)
        headers = {"Authorization": f"Bearer {token}"}

        # Clear incoming: gifted money & someone repays debt
        for msg, exp_amt in [
            ("được cho tiền 500k", 500000.0),
            ("mẹ cho 1tr", 1000000.0),
            ("Minh trả nợ 300k", 300000.0),
            ("thu nợ 200k", 200000.0),
            ("+500k trả nợ", 500000.0),
        ]:
            resp = test_client.post("/chat/transaction", json={"message": msg}, headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "saved", f"{msg} -> {data}"
            assert data["transaction"]["category"] == "Income"
            assert data["transaction"]["amount"] == exp_amt

        # Clear outgoing: user pays debt / transfers to someone / consumption via ck
        for msg, exp_cat, exp_amt in [
            ("trả nợ bạn 250k", "Transfer", -250000.0),
            ("ck cho Nam 400k", "Transfer", -400000.0),
            ("ck ăn xôi 50k", "Food", -50000.0),
        ]:
            resp = test_client.post("/chat/transaction", json={"message": msg}, headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "saved", f"{msg} -> {data}"
            assert data["transaction"]["category"] == exp_cat
            assert data["transaction"]["amount"] == exp_amt

        # Truly ambiguous direction -> clarify_direction
        for amb_msg in ["trả nợ 500k", "cho 200k", "ck 500k"]:
            resp = test_client.post("/chat/transaction", json={"message": amb_msg}, headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "clarify_direction", f"{amb_msg} -> {data}"
            assert data["draft"]["inflow_category"] == "Income"
            assert data["draft"]["outflow_category"] == "Transfer"

    def test_chat_batch_preview_and_comma_safety(self, test_client):
        """Verify multi-item chat messages return batch_preview while comma inside single item stays single."""
        uid = f"chat-batch-{uuid.uuid4().hex[:8]}"
        token = _ensure_test_user_token(uid)
        headers = {"Authorization": f"Bearer {token}"}

        expected_yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        batch_msg = "Hôm qua ăn sáng 30k, mẹ cho 500k, trả nợ 200k"
        resp = test_client.post("/chat/transaction", json={"message": batch_msg}, headers=headers)
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "batch_preview"
        items = data["items"]
        assert len(items) == 3

        assert items[0]["date"] == expected_yesterday
        assert items[0]["category"] == "Food"
        assert items[0]["amount"] == -30000.0
        assert items[0]["needs_direction"] is False

        assert items[1]["date"] == expected_yesterday
        assert items[1]["category"] == "Income"
        assert items[1]["amount"] == 500000.0
        assert items[1]["needs_direction"] is False

        assert items[2]["date"] == expected_yesterday
        assert items[2]["needs_direction"] is True

        # Comma inside a single description without multiple amounts must NOT trigger batch_preview
        single_resp = test_client.post(
            "/chat/transaction",
            json={"message": "Mua hoa, bánh kem 150k"},
            headers=headers,
        )
        assert single_resp.status_code == 200
        assert single_resp.json()["status"] == "saved"
        assert single_resp.json()["transaction"]["amount"] == -150000.0

    def test_chat_transaction_shorthand_millions_and_hundreds(self, test_client):
        """Verify Vietnamese shorthand amounts ('1tr5', '1 triệu rưỡi', '2 trăm 5', '50k5') without confusing trăm vs triệu."""
        # Ensure quantity after 'k' is NOT swallowed
        coffee_parts = _extract_txn_parts("cà phê 25k 2 ly")
        assert coffee_parts["amount"] == 25000.0
        assert "2 ly" in coffee_parts["description"]

        # Ensure explicit date is preserved alongside shorthand amount
        salary_parts = _extract_txn_parts("lương 1tr5 ngày 17/12")
        assert salary_parts["amount"] == 1500000.0
        assert salary_parts["description"] == "lương"
        assert salary_parts["date"].endswith("-12-17")

        uid = f"chat-short-{uuid.uuid4().hex[:8]}"
        token = _ensure_test_user_token(uid)
        headers = {"Authorization": f"Bearer {token}"}

        cases = [
            ("lương 1tr5 ngày 17/12", "Income", 1500000.0),
            ("lương 1 triệu 5", "Income", 1500000.0),
            ("lương 1 triệu rưỡi", "Income", 1500000.0),
            ("mua áo 1tr25", "Shopping", -1250000.0),
            ("mua áo 2 trăm", "Shopping", -200000.0),
            ("mua áo 2 trăm 5", "Shopping", -250000.0),
            ("mua áo 2 trăm rưỡi", "Shopping", -250000.0),
            ("mua áo 2 trăm nghìn", "Shopping", -200000.0),
            ("mua áo 1trăm5", "Shopping", -150000.0),
            ("đổ xăng 1lít5", "Transport", -150000.0),
            ("ăn sáng 50k5", "Food", -50500.0),
            ("cà phê 25k 2 ly", "Food", -25000.0),
        ]
        for msg, exp_cat, exp_amt in cases:
            resp = test_client.post("/chat/transaction", json={"message": msg}, headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "saved", f"{msg} -> {data}"
            assert data["transaction"]["category"] == exp_cat, f"{msg} -> {data}"
            assert data["transaction"]["amount"] == exp_amt, f"{msg} -> {data}"
