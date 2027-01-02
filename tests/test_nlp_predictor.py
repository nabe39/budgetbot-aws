"""Unit tests for NLP Transaction Predictor interface (KAN-16 / FR-10)."""
import pytest
from src.nlp.predictor import predict_transaction, get_models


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

    def test_predict_empty_or_whitespace_input(self):
        """Verify empty string returns Other with low confidence."""
        res = predict_transaction("")
        assert res["category"] == "Other"
        assert res["confidence_level"] == "low"

        res_spaces = predict_transaction("     ")
        assert res_spaces["category"] == "Other"
        assert res_spaces["confidence_level"] == "low"

    def test_predict_opaque_code_fallback(self):
        """Verify opaque bank codes return Other."""
        res = predict_transaction("FT2601029484910")
        assert res["category"] == "Other"

    def test_predict_income_amount_heuristic(self):
        """Verify positive amount with salary keywords ensures Income category."""
        res = predict_transaction("Chuyen khoan luong thang 05", amount=15000000)
        assert res["category"] == "Income"
        assert res["confidence"] >= 0.85


class TestFastAPIPredictIntegration:
    @pytest.fixture
    def test_client(self):
        from fastapi.testclient import TestClient
        from src.app import app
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

    def test_fastapi_predict_batch_endpoint(self, test_client):
        """Verify POST /predict/batch handles multiple transaction descriptions."""
        headers = {"Authorization": f"Bearer {_ensure_test_user_token('test-predict-user')}"}
        payload = {
            "items": [
                {"description": "Tien dien EVN thang 5", "amount": -450000},
                {"description": "Nhan luong thang 5", "amount": 20000000},
                {"description": "GrabBike ve nha", "amount": -32000},
            ]
        }
        response = test_client.post("/predict/batch", json=payload, headers=headers)
        assert response.status_code == 200
        data = response.json()
        assert "predictions" in data
        assert len(data["predictions"]) == 3
        cats = [p["category"] for p in data["predictions"]]
        assert cats == ["Utilities", "Income", "Transport"]

    def test_nlp_ai_adapter(self):
        """Verify NLPAI adapter satisfies the AI interface."""
        from src.adapters.ai import NLPAI
        adapter = NLPAI()
        result = adapter.categorize("Cơm tấm sườn bì chả", amount=-45000)
        assert result["category"] == "Food"
        assert result["confidence"] in ("high", "medium", "low")
        assert "confidence_score" in result
        assert result["engine"] in ("logistic_regression", "linear_svc", "nlp_ml", "fallback_keyword", "food_intent_heuristic")

    def test_accent_insensitive_and_street_food_predictions(self):
        """Verify accented Vietnamese inputs and street food slang are correctly categorized."""
        samples = [
            ("ăn trưa", -50000, "Food"),
            ("an trua", 50000, "Food"),
            ("mua xoi het 20k", 20000, "Food"),
            ("ck 5k tien xoi", 5000, "Food"),
            ("ck tien tra sua", -35000, "Food"),
            ("chuyển khoản ăn xôi", -20000, "Food"),
            ("chuyển khoản 50k tiền nhậu cho Tùng", -50000, "Food"),
            ("chuyển khoản mua đồ", -150000, "Shopping"),
            ("ck tiền mua hoa tặng quà", -30000, "Shopping"),
            ("CK mừng cưới bạn thân", -500000, "Shopping"),
            ("Bách Hóa Xanh mua thịt cá rau củ", -180000, "Food"),
            ("chuyển khoản trả nợ bạn", -500000, "Transfer"),
            ("mua banh mi 15k", None, "Food"),
            ("tiền điện EVN", -450000, "Utilities"),
            ("tiền thuê nhà tháng 05", -4500000, "Utilities"),
        ]
        for desc, amt, exp_cat in samples:
            res = predict_transaction(desc, amount=amt)
            assert res["category"] == exp_cat
            assert res["confidence_level"] in ("high", "medium")

    def test_local_ai_transfer_vs_consumption_priority(self):
        """Verify LocalAI prioritizes consumption purpose over generic 'chuyển khoản' keyword."""
        from src.adapters.ai import LocalAI
        local = LocalAI()
        assert local.categorize("chuyển khoản ăn xôi", -20000, "2026-11-27")["category"] == "Food"
        assert local.categorize("chuyển khoản mua đồ", -150000, "2026-11-27")["category"] == "Shopping"
        assert local.categorize("ck tiền mua hoa tặng quà", -30000, "2026-11-27")["category"] == "Shopping"
        assert local.categorize("CK mừng cưới bạn", -500000, "2026-11-27")["category"] == "Shopping"
        assert local.categorize("lì xì cho cháu", -200000, "2026-11-27")["category"] == "Shopping"
        assert local.categorize("Bách Hóa Xanh mua thịt cá", -150000, "2026-11-27")["category"] == "Food"
        assert local.categorize("chuyển khoản 50k tiền nhậu cho Tùng", -50000, "2026-11-27")["category"] == "Food"
        assert local.categorize("chuyển khoản trả nợ bạn", -500000, "2026-11-27")["category"] == "Transfer"
        assert local.categorize("chuyển khoản đến Nguyễn Văn A", -500000, "2026-11-27")["category"] == "Transfer"
        assert local.categorize("Chuyen tien tra phong tro thang 05", -4500000, "2026-11-27")["category"] == "Utilities"

    def test_chat_transaction_slang_parsing(self, test_client):
        """Verify _parse_chat_txn via POST /chat/transaction handles Vietnamese slang amounts and categories."""
        from src.auth import create_access_token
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
        import uuid
        from src.auth import create_access_token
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

    def test_chat_transaction_custom_and_updated_date(self, test_client):
        """Verify /chat/transaction supports natural Vietnamese dates and date-change commands."""
        import datetime
        import uuid
        from src.auth import create_access_token

        uid = f"chat-date-{uuid.uuid4().hex[:8]}"
        token = _ensure_test_user_token(uid)
        headers = {"Authorization": f"Bearer {token}"}

        # 1. Add transaction with explicit Vietnamese word date ("ngày 15 tháng 11 năm 2026")
        r_add = test_client.post(
            "/chat/transaction",
            json={"message": "ăn bún bò 45k ngày 15 tháng 11 năm 2026"},
            headers=headers,
        )
        assert r_add.status_code == 200
        assert r_add.json()["status"] == "saved"
        assert r_add.json()["transaction"]["date"] == "2026-11-15"

        # 2. Add transaction with relative Vietnamese date ("hôm kia")
        expected_hom_kia = (datetime.date.today() - datetime.timedelta(days=2)).isoformat()
        r_nat = test_client.post(
            "/chat/transaction",
            json={"message": "mua cà phê 35k hôm kia"},
            headers=headers,
        )
        assert r_nat.status_code == 200
        assert r_nat.json()["status"] == "saved"
        assert r_nat.json()["transaction"]["date"] == expected_hom_kia

        # 3. Natural-language date change command ("đổi ngày giao dịch ... thành ...")
        r_chg = test_client.post(
            "/chat/transaction",
            json={"message": "đổi ngày giao dịch ăn bún bò thành ngày 20 tháng 11 năm 2026"},
            headers=headers,
        )
        assert r_chg.status_code == 200
        assert r_chg.json()["status"] == "updated"
        assert r_chg.json()["transaction"]["date"] == "2026-11-20"
        assert r_chg.json()["transaction"]["description"] == "ăn bún bò"

        # 4. Natural-language relative date change command ("sửa thời gian ... sang hôm qua")
        expected_yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        r_rel = test_client.post(
            "/chat/transaction",
            json={"message": "sửa thời gian giao dịch mua cà phê sang hôm qua"},
            headers=headers,
        )
        assert r_rel.status_code == 200
        assert r_rel.json()["status"] == "updated"
        assert r_rel.json()["transaction"]["date"] == expected_yesterday
        assert r_rel.json()["transaction"]["description"] == "mua cà phê"

    def test_income_gift_debt_repayment_and_direction_clarification(self, test_client):
        """Verify gifted money and debt repayment received map to Income(+), while ambiguous phrases ask."""
        import uuid
        from src.auth import create_access_token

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
        import datetime
        import uuid
        from src.auth import create_access_token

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

    def test_borrowing_lending_and_positive_external_ck(self, test_client):
        """Verify borrowing -> Transfer(+), lending -> Transfer(-), and external positive CK -> Income(+)."""
        import uuid
        from src.auth import create_access_token

        # Direct predictor checks (statement CSV / amount-aware behavior)
        assert predict_transaction("CK Nguyen Van A", amount=500000)["category"] == "Income"
        assert predict_transaction("Chuyen khoan tu Vietcombank", amount=1500000)["category"] == "Income"
        assert predict_transaction("Chuyen khoan noi bo", amount=2000000)["category"] == "Transfer"
        assert predict_transaction("Rut vi MoMo", amount=1000000)["category"] == "Transfer"
        assert predict_transaction("vay Nghĩa 500k", amount=500000)["category"] == "Transfer"
        assert predict_transaction("CK Nguyen Van A", amount=-500000)["category"] == "Transfer"

        uid = f"chat-borrow-{uuid.uuid4().hex[:8]}"
        token = _ensure_test_user_token(uid)
        headers = {"Authorization": f"Bearer {token}"}

        # Chat fast-add cases
        cases = [
            ("vay Nghĩa 500k", "Transfer", 500000.0),
            ("mượn bạn 1tr", "Transfer", 1000000.0),
            ("rút ví MoMo 2tr", "Transfer", 2000000.0),
            ("cho Nghĩa vay 500k", "Transfer", -500000.0),
            ("trả nợ vay 300k", "Transfer", -300000.0),
            ("+500k ck", "Income", 500000.0),
            ("CK từ Nguyễn Văn A 400k", "Income", 400000.0),
        ]
        for msg, exp_cat, exp_amt in cases:
            resp = test_client.post("/chat/transaction", json={"message": msg}, headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "saved", f"{msg} -> {data}"
            assert data["transaction"]["category"] == exp_cat, f"{msg} -> {data}"
            assert data["transaction"]["amount"] == exp_amt, f"{msg} -> {data}"


class TestNLPImprovementsAndLLMFallback:
    def test_outgoing_gifts_and_cosmetics_map_to_shopping(self):
        """Verify gifting & cosmetic phrases align with CATEGORY_TAXONOMY.md (Shopping), while incoming gifts stay Income."""
        shopping_cases = [
            ("tặng hoa", -150000),
            ("tặng son", -300000),
            ("tặng son ysl", -850000),
            ("tặng hoa cho bạn gái", -200000),
            ("tặng nước hoa", -900000),
            ("mua son", -300000),
            ("tặng áo", -250000),
            ("tang hoa cho ban gai", -200000),
        ]
        for desc, amt in shopping_cases:
            res = predict_transaction(desc, amount=amt)
            assert res["category"] == "Shopping", f"{desc} -> {res}"
            assert res["confidence_level"] == "high", f"{desc} -> {res}"

        # Incoming gift must remain Income
        inc = predict_transaction("được tặng 500k", amount=500000)
        assert inc["category"] == "Income"
        assert inc["confidence_level"] == "high"

        # "bảo tàng" (museum) unaccented must NOT be hijacked by "tang" (tặng)
        museum = predict_transaction("Ve tham quan bao tang chung tich chien tranh", amount=-40000)
        assert museum["category"] == "Entertainment", f"museum -> {museum}"

    def test_entertainment_and_drink_learned_phrases(self):
        """Verify newly added everyday phrases are no longer low-confidence misclassifications."""
        pb = predict_transaction("chụp hình photobooth", amount=-100000)
        assert pb["category"] == "Entertainment"
        assert pb["confidence_level"] in ("high", "medium")

        tea = predict_transaction("uống trà xanh", amount=-25000)
        assert tea["category"] == "Food"
        assert tea["confidence_level"] in ("high", "medium")

    def test_pyvi_underscore_oov_fix_rescues_mua_son_and_nuoc_hoa(self):
        """Verify accented inputs split into pyvi underscores still match unaccented TF-IDF tokens."""
        vec, clf = get_models()
        res_son = predict_transaction("mua son", amount=-300000, vectorizer=vec, classifier=clf)
        assert res_son["category"] == "Shopping"
        assert res_son["confidence_level"] == "high"

        res_perfume = predict_transaction("tặng nước hoa", amount=-900000, vectorizer=vec, classifier=clf)
        assert res_perfume["category"] == "Shopping"
        assert res_perfume["confidence_level"] == "high"

    def test_llm_low_confidence_fallback_with_mock_client(self, monkeypatch):
        """Verify classify_low_confidence_with_llm and allow_llm_fallback rescue unseen phrases safely."""
        from types import SimpleNamespace
        from src.nlp.llm_fallback import classify_low_confidence_with_llm

        calls = []

        class _FakeClient:
            class _Completions:
                def create(_self, **kwargs):
                    calls.append(kwargs)
                    return SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                message=SimpleNamespace(content='{"category": "Other", "confidence": 0.4}')
                            )
                        ]
                    )

            chat = SimpleNamespace(completions=_Completions())

        # Low-confidence / Other reply from LLM is rejected -> returns None
        assert classify_low_confidence_with_llm("xyz test", amount=-10000, client=_FakeClient()) is None
        assert len(calls) == 1

        # Opaque bank code skips LLM completely
        assert classify_low_confidence_with_llm("FT2601029484910", amount=-10000, client=_FakeClient()) is None
        assert len(calls) == 1

        # Good LLM classification rescues low-confidence prediction
        def _mock_rescue(desc, amount=None):
            return {
                "category": "Shopping",
                "confidence": 0.85,
                "confidence_level": "high",
                "engine": "llm_fallback",
            }

        monkeypatch.setattr("src.nlp.llm_fallback.classify_low_confidence_with_llm", _mock_rescue)
        rescued = predict_transaction("zyxqv unknown item", amount=-99000, allow_llm_fallback=True)
        assert rescued["category"] == "Shopping"
        assert rescued["engine"] == "llm_fallback"
        assert rescued["confidence_level"] == "high"

        # Opaque bank code does NOT invoke LLM even with allow_llm_fallback=True
        opaque = predict_transaction("FT2601029484910", amount=-50000, allow_llm_fallback=True)
        assert opaque["category"] == "Other"
        assert opaque["engine"] == "fallback"

        # When LLM fails (returns None), falls back cleanly to original NLP prediction
        monkeypatch.setattr("src.nlp.llm_fallback.classify_low_confidence_with_llm", lambda *a, **kw: None)
        fallback = predict_transaction("zyxqv unknown item", amount=-99000, allow_llm_fallback=True)
        assert fallback["category"] == "Other"
        assert fallback["confidence_level"] == "low"
        assert fallback["engine"] == "fallback"

    def test_savings_interest_and_annual_fee_not_misclassified(self):
        """Verify 'lãi tiết kiệm' stays Income and 'phí thường niên' is not matched as bonus ('thưởng')."""
        interest_pos = predict_transaction("Tiền lãi tiền gửi tiết kiệm kỳ hạn 6 tháng", amount=250000)
        assert interest_pos["category"] == "Income"
        interest_none = predict_transaction("Tiền lãi tiền gửi tiết kiệm kỳ hạn 6 tháng")
        assert interest_none["category"] == "Income"

        annual_fee = predict_transaction("Phí thường niên thẻ ghi nợ nội địa", amount=-66000)
        assert annual_fee["category"] == "Other"

    def test_chat_transaction_shorthand_millions_and_hundreds(self):
        """Verify Vietnamese shorthand amounts ('1tr5', '1 triệu rưỡi', '2 trăm 5', '50k5') without confusing trăm vs triệu."""
        import uuid
        from fastapi.testclient import TestClient
        from src.app import app
        from src.auth import create_access_token
        from src.handlers import _extract_txn_parts

        # Ensure quantity after 'k' is NOT swallowed
        coffee_parts = _extract_txn_parts("cà phê 25k 2 ly")
        assert coffee_parts["amount"] == 25000.0
        assert "2 ly" in coffee_parts["description"]

        # Ensure explicit date is preserved alongside shorthand amount
        salary_parts = _extract_txn_parts("lương 1tr5 ngày 17/12")
        assert salary_parts["amount"] == 1500000.0
        assert salary_parts["description"] == "lương"
        assert salary_parts["date"].endswith("-12-17")

        client = TestClient(app)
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
            resp = client.post("/chat/transaction", json={"message": msg}, headers=headers)
            assert resp.status_code == 200
            data = resp.json()
            assert data["status"] == "saved", f"{msg} -> {data}"
            assert data["transaction"]["category"] == exp_cat, f"{msg} -> {data}"
            assert data["transaction"]["amount"] == exp_amt, f"{msg} -> {data}"





