"""Unit tests for receipt image & PDF extraction and multi-file upload handling."""
from __future__ import annotations

import io
import json
from types import SimpleNamespace

from PIL import Image

from src.adapters.ai import LocalAI
from src.adapters.receipt_extractor import VisionReceiptExtractor
from src.adapters.storage import LocalStorage
from src.adapters.userstore import SQLiteUserStore
from src import handlers


def _make_png_bytes(width: int = 200, height: int = 120, mode: str = "RGBA") -> bytes:
    img = Image.new(mode, (width, height), color=(240, 200, 180, 255) if mode == "RGBA" else (240, 200, 180))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_text_pdf_bytes(text: str) -> bytes:
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((50, 72), text)
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


class _FakeOpenAIClient:
    """Minimal mock of openai.OpenAI supporting models.list() and chat.completions.create()."""

    def __init__(self, reply_text: str, active_model: str = "qwen2.5-vl-7b"):
        self.reply_text = reply_text
        self.calls: list[dict] = []

        class _Models:
            def list(_self):
                return SimpleNamespace(
                    data=[SimpleNamespace(id=active_model, loaded=True, status="loaded")]
                )

        class _Completions:
            def create(_self, **kwargs):
                self.calls.append(kwargs)
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=self.reply_text))]
                )

        self.models = _Models()
        self.chat = SimpleNamespace(completions=_Completions())


class _FakeAPIError(Exception):
    def __init__(self, message: str, status_code: int):
        super().__init__(message)
        self.status_code = status_code


class _SelectiveOpenAIClient:
    """Mock OpenAI client that can fail Vision calls or specific models."""

    def __init__(self, handler):
        self.calls: list[dict] = []
        self._handler = handler

        class _Models:
            def list(_self):
                return SimpleNamespace(data=[])

        class _Completions:
            def create(_self, **kwargs):
                self.calls.append(kwargs)
                reply = self._handler(kwargs)
                return SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content=reply))]
                )

        self.models = _Models()
        self.chat = SimpleNamespace(completions=_Completions())


def _has_image_url(kwargs: dict) -> bool:
    for msg in kwargs.get("messages", []):
        content = msg.get("content")
        if isinstance(content, list) and any(
            isinstance(part, dict) and part.get("type") == "image_url" for part in content
        ):
            return True
    return False


def test_extract_from_image_consolidates_receipt_with_vat_and_auto_model():
    reply = """<think>Analyzing Vietnamese restaurant bill...</think>
```json
{
  "doc_type": "receipt",
  "merchant": "Highlands Coffee",
  "transactions": [
    {
      "date": "11/12/2026",
      "description": "Phin Sua Da, Banh Mi Que",
      "amount": "108.000đ",
      "suggested_category": "Food",
      "has_explicit_date": true,
      "has_clear_total": true
    }
  ]
}
```"""
    fake_client = _FakeOpenAIClient(reply, active_model="qwen2.5-vl-7b")
    extractor = VisionReceiptExtractor(base_url="http://localhost:8000/v1", model="auto", client=fake_client)

    res = extractor.extract_from_image(_make_png_bytes(), filename="bill_highlands.png")
    assert res["doc_type"] == "receipt"
    assert res["source_mode"] == "vision_image"
    assert len(res["transactions"]) == 1
    txn = res["transactions"][0]
    assert txn["date"] == "2026-12-11"
    assert txn["amount"] == -108000.0
    assert "Highlands Coffee" in txn["description"]
    assert txn["suggested_category"] == "Food"
    assert fake_client.calls[0]["model"] == "qwen2.5-vl-7b"


def test_extract_from_pdf_text_mode_extracts_multiple_bank_statement_rows():
    statement_text = (
        "SAO KE TAI KHOAN NGAN HANG VIETCOMBANK\n"
        "01/12/2026 | Thanh toan GrabFood | -75.000 VND\n"
        "02/12/2026 | Nhan luong thang 12 | +15.000.000 VND\n"
        "03/12/2026 | Tien dien EVN thang 11 | -450.000 VND\n"
    )
    reply = json.dumps(
        {
            "doc_type": "bank_statement",
            "transactions": [
                {"date": "2026-12-01", "description": "Thanh toan GrabFood", "amount": -75000, "suggested_category": "Food"},
                {"date": "2026-12-02", "description": "Nhan luong thang 12", "amount": 15000000, "suggested_category": "Income"},
                {"date": "2026-12-03", "description": "Tien dien EVN thang 11", "amount": -450000, "suggested_category": "Utilities"},
            ],
        }
    )
    fake_client = _FakeOpenAIClient(reply)
    extractor = VisionReceiptExtractor(base_url="http://localhost:8000/v1", model="test-llm", client=fake_client)

    res = extractor.extract_from_pdf(_make_text_pdf_bytes(statement_text), filename="vcb_dec.pdf")
    assert res["source_mode"] == "pdf_text"
    assert res["doc_type"] == "bank_statement"
    assert len(res["transactions"]) == 3
    assert res["transactions"][1]["amount"] == 15000000.0


def test_handle_upload_image_end_to_end_and_missing_date_downgrades_confidence(tmp_path):
    storage = LocalStorage(str(tmp_path / "uploads"))
    store = SQLiteUserStore(str(tmp_path / "txns.db"))
    ai = LocalAI()

    reply = json.dumps(
        {
            "doc_type": "receipt",
            "merchant": "Quan Com Tam",
            "transactions": [
                {
                    "date": None,
                    "description": "Com tam suon bi cha",
                    "amount": -65000,
                    "suggested_category": "Food",
                    "has_explicit_date": False,
                    "has_clear_total": True,
                }
            ],
        }
    )
    extractor = VisionReceiptExtractor(
        base_url="http://localhost:8000/v1",
        model="test-vlm",
        client=_FakeOpenAIClient(reply),
    )

    res = handlers.handle_upload(
        user_id="user-1",
        filename="bill_com_tam.jpg",
        data=_make_png_bytes(),
        ai_client=ai,
        storage=storage,
        userstore=store,
        auto_commit=False,
        receipt_extractor=extractor,
    )
    assert res["status"] == "COMPLETED"
    assert res["rows_parsed"] == 1
    assert res["source_mode"] == "vision_image"
    txn = res["all_transactions"][0]
    assert txn["category"] == "Food"
    assert txn["amount"] == -65000.0
    assert txn["confidence"] == "low"  # Missing date forces human review
    assert txn["source_file"] == "bill_com_tam.jpg"
    assert len(res["needs_review"]) == 1


def test_extract_from_image_falls_back_to_ocr_on_vision_503():
    reply = json.dumps(
        {
            "doc_type": "receipt",
            "merchant": "Highlands Coffee",
            "transactions": [
                {
                    "date": "2026-12-28",
                    "description": "Highlands Coffee - Phin Sua Da",
                    "amount": -108000,
                    "suggested_category": "Food",
                }
            ],
        }
    )

    def _handler(kwargs: dict) -> str:
        if _has_image_url(kwargs):
            raise _FakeAPIError(
                "Error code: 503 - content safety screening is temporarily unavailable",
                status_code=503,
            )
        return reply

    client = _SelectiveOpenAIClient(_handler)
    ocr_calls: list[int] = []

    def _fake_ocr(img_bytes: bytes) -> str:
        ocr_calls.append(len(img_bytes))
        return "Highlands Coffee\nNgay: 28/12/2026\nTong cong: 108.000d"

    extractor = VisionReceiptExtractor(
        base_url="https://integrate.api.nvidia.com/v1",
        model="nvidia/nemotron-3.5-super-vl-120b-a12b",
        client=client,
        ocr_fn=_fake_ocr,
    )

    res = extractor.extract_from_image(_make_png_bytes(), filename="highlands.jpg")
    assert res["source_mode"] == "vision_ocr_fallback"
    assert len(res["transactions"]) == 1
    assert res["transactions"][0]["amount"] == -108000.0
    assert len(ocr_calls) == 1
    assert len(client.calls) == 2
    assert _has_image_url(client.calls[0]) is True
    assert _has_image_url(client.calls[1]) is False
