"""Receipt image and PDF statement extractor powered by OpenAI-compatible Vision/Text LLMs.

Supports:
- Receipt / bill / bank-transfer images (.png, .jpg, .jpeg, .webp) -> 1 consolidated transaction
  using final grand total (VAT & service fee included, discount subtracted; ignores cash tendered/change).
- Text-based bank statement PDFs (.pdf) -> text extraction via pypdf + LLM structuring.
- Scanned/image PDFs (.pdf) -> page rasterization via PyMuPDF (fitz) + Vision LLM extraction.

Compatible with any OpenAI-compatible endpoint: Unsloth Studio, Ollama (qwen2.5-vl, gemma3, etc.),
OpenAI (gpt-4o-mini), OpenRouter, Groq, or Gemini OpenAI-compatible API.
"""
from __future__ import annotations

import base64
from datetime import datetime
import io
import json
import logging
from pathlib import Path
import re
import threading
from typing import Any, Callable, Optional

from pydantic import BaseModel, Field

from pfm_rag.time_utils import today_local
from src.adapters.statement_parser import normalize_date, parse_vietnamese_amount
from src.config import config

logger = logging.getLogger(__name__)

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
PDF_EXTENSIONS = {".pdf"}
SUPPORTED_MEDIA_EXTENSIONS = IMAGE_EXTENSIONS | PDF_EXTENSIONS

STANDARD_CATEGORIES = (
    "Food",
    "Transport",
    "Shopping",
    "Utilities",
    "Entertainment",
    "Health",
    "Subscriptions",
    "Income",
    "Transfer",
    "Other",
)
_CATEGORY_MAP = {c.lower(): c for c in STANDARD_CATEGORIES}
_THINK_BLOCK_RE = re.compile(r"<(?:think|thought)>.*?</(?:think|thought)>", re.DOTALL | re.IGNORECASE)
_UNCLOSED_THINK_RE = re.compile(r"<(?:think|thought)>.*$", re.DOTALL | re.IGNORECASE)
_OCR_ENGINE_LOCK = threading.Lock()
_OCR_ENGINE: Optional[Any] = None
_OCR_FALLBACK_STATUS_CODES = {400, 404, 410, 415, 422, 429, 500, 502, 503, 504}
_OCR_FALLBACK_KEYWORDS = (
    "content safety",
    "temporarily unavailable",
    "image_url",
    "multimodal",
    "vision",
    "timed out",
    "timeout",
    "503",
    "502",
    "504",
    "429",
)

RECEIPT_SYSTEM_PROMPT = """You are a precise Vietnamese personal finance document parser for BudgetBot.
Extract transaction(s) from the provided receipt image, bank transfer screenshot, or bank statement text/page.

STRICT RULES:
1. Determine `doc_type`:
   - "receipt": restaurant/cafe/supermarket/retail/utility bill or invoice.
   - "bank_transfer": mobile banking / e-wallet transfer confirmation screenshot (Vietcombank, Techcombank, Momo, ZaloPay, etc.).
   - "bank_statement": multi-row bank statement listing multiple transactions.
2. For "receipt" and "bank_transfer":
   - Return EXACTLY ONE consolidated transaction representing the FINAL AMOUNT ACTUALLY PAID (grand total including VAT, service charge, shipping, and after subtracting any discounts/vouchers).
   - NEVER use "Tiền khách đưa" (cash tendered) or "Tiền thối lại" (change) as the amount.
   - Put the merchant/store name + brief summary of main items in `description` in Vietnamese (e.g. "Highlands Coffee - Phin Sữa Đá, Bánh Mì Que" or "Quán Phở ABC - Phở bò, Trà đá").
3. For "bank_statement":
   - Extract EVERY transaction row visible on the page/text as a separate item in `transactions`.
4. Amounts (VND):
   - Return numeric values WITHOUT currency symbols or separators (e.g. "108.000đ" -> -108000).
   - Expenses / outgoing payments MUST be NEGATIVE (e.g. -108000).
   - Income / incoming transfers / refunds MUST be POSITIVE (e.g. 5000000).
5. Dates:
   - Format as "YYYY-MM-DD" (Vietnamese receipts usually use DD/MM/YYYY).
   - If the date is missing, cut off, or unreadable, set `date` to null and `has_explicit_date` to false.
6. Confidence flags:
   - Set `has_clear_total` to false if the total amount is blurry, cut off, or ambiguous.
7. Categories:
   - Choose `suggested_category` from ONLY: Food, Transport, Shopping, Utilities, Entertainment, Health, Subscriptions, Income, Transfer, Other.

Respond STRICTLY with raw valid JSON (no markdown fences, no commentary) matching this schema:
{
  "doc_type": "receipt",
  "merchant": "Highlands Coffee",
  "transactions": [
    {
      "date": "2026-12-11",
      "description": "Highlands Coffee - Phin Sữa Đá, Bánh Mì Que",
      "amount": -108000,
      "suggested_category": "Food",
      "has_explicit_date": true,
      "has_clear_total": true
    }
  ]
}"""


class ReceiptExtractionError(RuntimeError):
    """Raised when an image or PDF cannot be read or Vision LLM extraction fails."""


class ExtractedTransactionItem(BaseModel):
    date: Optional[str] = None
    description: str = ""
    amount: Any = 0.0
    suggested_category: Optional[str] = None
    has_explicit_date: bool = True
    has_clear_total: bool = True
    is_income: Optional[bool] = None


class ExtractionPayload(BaseModel):
    doc_type: str = "receipt"
    merchant: Optional[str] = None
    transactions: list[ExtractedTransactionItem] = Field(default_factory=list)


def is_media_file(filename: str) -> bool:
    return Path(filename or "").suffix.lower() in SUPPORTED_MEDIA_EXTENSIONS


def is_image_file(filename: str) -> bool:
    return Path(filename or "").suffix.lower() in IMAGE_EXTENSIONS


def is_pdf_file(filename: str) -> bool:
    return Path(filename or "").suffix.lower() in PDF_EXTENSIONS


def _pick_active_model_id(models_data: Any) -> Optional[str]:
    """Select the first loaded model ID from GET /v1/models (Unsloth Studio / Ollama / LM Studio)."""
    if not models_data:
        return None
    fallback_id: Optional[str] = None
    for item in models_data:
        if isinstance(item, dict):
            model_id = item.get("id")
            loaded = item.get("loaded")
            status = item.get("status")
            status_val = status.get("value") if isinstance(status, dict) else getattr(status, "value", None)
        else:
            model_id = getattr(item, "id", None)
            loaded = getattr(item, "loaded", None)
            status = getattr(item, "status", None)
            status_val = status.get("value") if isinstance(status, dict) else getattr(status, "value", None)
        if not model_id:
            continue
        model_id_str = str(model_id)
        if fallback_id is None:
            fallback_id = model_id_str
        if loaded is True or status_val == "loaded":
            return model_id_str
    return fallback_id


def _encode_jpeg_bytes_to_data_uri(jpeg_bytes: bytes) -> str:
    b64 = base64.b64encode(jpeg_bytes).decode("ascii")
    return f"data:image/jpeg;base64,{b64}"


def _preprocess_image_to_jpeg_bytes(
    data: bytes,
    max_dim: Optional[int] = None,
    jpeg_quality: int = 85,
) -> bytes:
    """Validate, auto-rotate (EXIF), resize, and JPEG-encode raw image bytes."""
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ReceiptExtractionError(
            "Thiếu thư viện Pillow để xử lý ảnh. Vui lòng cài đặt: pip install pillow"
        ) from exc

    resolved_max_dim = max_dim if max_dim is not None else config.vision_image_max_dim
    try:
        with Image.open(io.BytesIO(data)) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode in ("RGBA", "LA", "P"):
                rgba = img.convert("RGBA")
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.split()[-1])
                img = background
            elif img.mode != "RGB":
                img = img.convert("RGB")

            if resolved_max_dim and max(img.size) > resolved_max_dim:
                img.thumbnail((resolved_max_dim, resolved_max_dim), Image.Resampling.LANCZOS)

            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
            return buf.getvalue()
    except ReceiptExtractionError:
        raise
    except Exception as exc:
        raise ReceiptExtractionError(f"Không thể đọc tệp ảnh (ảnh bị lỗi hoặc không đúng định dạng): {exc}") from exc


def preprocess_image_to_data_uri(
    data: bytes,
    max_dim: Optional[int] = None,
    jpeg_quality: int = 85,
) -> str:
    """Validate, auto-rotate (EXIF), resize, and JPEG-encode raw image bytes to a data URI."""
    jpeg_bytes = _preprocess_image_to_jpeg_bytes(data, max_dim=max_dim, jpeg_quality=jpeg_quality)
    return _encode_jpeg_bytes_to_data_uri(jpeg_bytes)


def _get_ocr_engine() -> Any:
    """Lazily initialize and cache a local RapidOCR ONNX engine (Latin/Vietnamese)."""
    global _OCR_ENGINE
    if _OCR_ENGINE is not None:
        return _OCR_ENGINE
    with _OCR_ENGINE_LOCK:
        if _OCR_ENGINE is not None:
            return _OCR_ENGINE
        try:
            from rapidocr import EngineType, LangRec, ModelType, OCRVersion, RapidOCR

            try:
                _OCR_ENGINE = RapidOCR(
                    params={
                        "Rec.engine_type": EngineType.ONNXRUNTIME,
                        "Rec.lang_type": LangRec.LATIN,
                        "Rec.model_type": ModelType.MOBILE,
                        "Rec.ocr_version": OCRVersion.PPOCRV5,
                    }
                )
            except Exception as exc:
                logger.warning("RapidOCR Latin PP-OCRv5 init failed (%s); falling back to default RapidOCR().", exc)
                _OCR_ENGINE = RapidOCR()
            return _OCR_ENGINE
        except ImportError:
            pass

        try:
            from rapidocr_onnxruntime import RapidOCR as LegacyRapidOCR

            _OCR_ENGINE = LegacyRapidOCR()
            return _OCR_ENGINE
        except ImportError as exc:
            raise ReceiptExtractionError(
                "Thiếu thư viện RapidOCR để chạy OCR dự phòng. Vui lòng cài đặt: pip install rapidocr"
            ) from exc


def _format_ocr_lines(boxes: Any, txts: Any) -> str:
    """Group OCR detections into horizontal reading-order lines for receipt layouts."""
    if not txts:
        return ""
    txt_list = [str(t or "").strip() for t in txts]
    if boxes is None or len(boxes) != len(txt_list):
        return "\n".join(t for t in txt_list if t)

    items: list[tuple[float, float, float, str]] = []
    for box, text in zip(boxes, txt_list):
        if not text:
            continue
        try:
            ys = [float(pt[1]) for pt in box]
            xs = [float(pt[0]) for pt in box]
            if not ys or not xs:
                continue
            y_center = (min(ys) + max(ys)) / 2.0
            height = max(1.0, max(ys) - min(ys))
            x_left = min(xs)
            items.append((y_center, height, x_left, text))
        except Exception:
            continue

    if not items:
        return "\n".join(t for t in txt_list if t)

    items.sort(key=lambda item: (item[0], item[2]))
    rows: list[list[tuple[float, float, float, str]]] = []
    row_ys: list[float] = []
    row_hs: list[float] = []

    for item in items:
        y_center, height, _, _ = item
        placed = False
        for idx in range(len(rows) - 1, -1, -1):
            tol = max(10.0, 0.55 * max(height, row_hs[idx]))
            if abs(y_center - row_ys[idx]) <= tol:
                rows[idx].append(item)
                n = len(rows[idx])
                row_ys[idx] = ((row_ys[idx] * (n - 1)) + y_center) / n
                row_hs[idx] = max(row_hs[idx], height)
                placed = True
                break
        if not placed:
            rows.append([item])
            row_ys.append(y_center)
            row_hs.append(height)

    lines: list[str] = []
    for row in rows:
        row.sort(key=lambda item: item[2])
        lines.append("   ".join(item[3] for item in row))
    return "\n".join(lines).strip()


def extract_image_text_ocr(
    data: bytes,
    max_dim: Optional[int] = None,
    ocr_engine: Optional[Any] = None,
) -> str:
    """Extract reading-order text from an image using local RapidOCR."""
    jpeg_bytes = _preprocess_image_to_jpeg_bytes(data, max_dim=max_dim, jpeg_quality=90)
    engine = ocr_engine or _get_ocr_engine()
    result = engine(jpeg_bytes)

    if hasattr(result, "txts"):
        boxes = getattr(result, "boxes", None)
        txts = getattr(result, "txts", None)
        return _format_ocr_lines(boxes, txts)

    if isinstance(result, tuple) and result:
        items = result[0] or []
        boxes = [it[0] for it in items if isinstance(it, (list, tuple)) and len(it) >= 2]
        txts = [it[1] for it in items if isinstance(it, (list, tuple)) and len(it) >= 2]
        return _format_ocr_lines(boxes, txts)

    return ""


def _extract_http_status(exc: Exception) -> Optional[int]:
    code = getattr(exc, "status_code", None)
    if isinstance(code, int):
        return code
    resp = getattr(exc, "response", None)
    if resp is not None:
        r_code = getattr(resp, "status_code", None)
        if isinstance(r_code, int):
            return r_code
    msg = str(exc).lower()
    for candidate in (400, 401, 403, 404, 410, 415, 422, 429, 500, 502, 503, 504):
        if f"error code: {candidate}" in msg or f"status {candidate}" in msg or f"http {candidate}" in msg:
            return candidate
    return None


def _is_ocr_fallback_eligible(exc: Exception) -> bool:
    """Return True when a Vision LLM failure should fall back to local OCR + Text LLM."""
    candidates: list[Exception] = [exc]
    cause = exc.__cause__
    if isinstance(cause, Exception):
        candidates.append(cause)

    combined_msg = " ".join(str(c) for c in candidates).lower()
    if "vision_llm_base_url" in combined_msg or "chưa cấu hình" in combined_msg:
        return False

    for c in candidates:
        status = _extract_http_status(c)
        if status in (401, 403):
            return False

    for c in candidates:
        status = _extract_http_status(c)
        if status in _OCR_FALLBACK_STATUS_CODES:
            return True
        cls_name = type(c).__name__.lower()
        if any(
            tok in cls_name
            for tok in (
                "timeout",
                "connectionerror",
                "connecterror",
                "ratelimit",
                "internalserver",
                "serviceunavailable",
                "apiconnection",
            )
        ):
            return True

    return any(kw in combined_msg for kw in _OCR_FALLBACK_KEYWORDS)


def extract_pdf_text(data: bytes) -> str:
    """Extract embedded text from a PDF using pypdf."""
    try:
        import pypdf
    except ImportError:
        return ""

    text_parts: list[str] = []
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        for page in reader.pages:
            extracted = page.extract_text()
            if extracted:
                text_parts.append(extracted)
    except Exception as exc:
        logger.debug("pypdf text extraction failed: %s", exc)
        return ""
    return "\n".join(text_parts).strip()


def render_pdf_pages_to_jpeg_bytes(
    data: bytes,
    max_pages: Optional[int] = None,
    max_dim: Optional[int] = None,
    dpi: int = 170,
    return_total: bool = False,
):
    """Render PDF pages to normalized JPEG bytes via PyMuPDF (fitz)."""
    try:
        import pymupdf
    except ImportError as exc:
        raise ReceiptExtractionError(
            "PDF dạng scan cần thư viện PyMuPDF để chuyển sang ảnh. Vui lòng cài đặt: pip install pymupdf"
        ) from exc

    resolved_max_pages = max_pages if max_pages is not None else config.vision_max_pdf_pages
    page_jpegs: list[bytes] = []
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ReceiptExtractionError(f"Không thể mở tệp PDF: {exc}") from exc

    try:
        total_pages = len(doc)
        page_count = min(total_pages, max(1, resolved_max_pages))
        zoom = dpi / 72.0
        matrix = pymupdf.Matrix(zoom, zoom)
        for idx in range(page_count):
            pix = doc[idx].get_pixmap(matrix=matrix, alpha=False)
            png_bytes = pix.tobytes("png")
            page_jpegs.append(_preprocess_image_to_jpeg_bytes(png_bytes, max_dim=max_dim))
    finally:
        doc.close()

    if return_total:
        return page_jpegs, total_pages
    return page_jpegs


def render_pdf_pages_to_data_uris(
    data: bytes,
    max_pages: Optional[int] = None,
    max_dim: Optional[int] = None,
    dpi: int = 170,
) -> list[str]:
    """Render PDF pages to JPEG data URIs via PyMuPDF (fitz) for scanned/image PDFs."""
    return [
        _encode_jpeg_bytes_to_data_uri(jpeg_bytes)
        for jpeg_bytes in render_pdf_pages_to_jpeg_bytes(data, max_pages=max_pages, max_dim=max_dim, dpi=dpi)
    ]


def _clean_json_text(raw_text: str) -> str:
    text = _THINK_BLOCK_RE.sub("", raw_text or "")
    text = _UNCLOSED_THINK_RE.sub("", text).strip()
    if "```" in text:
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()
    return text


def _parse_extraction_json(raw_text: str) -> ExtractionPayload:
    cleaned = _clean_json_text(raw_text)
    start_idx = cleaned.find("{")
    end_idx = cleaned.rfind("}")
    if start_idx == -1 or end_idx == -1 or end_idx <= start_idx:
        raise ReceiptExtractionError(f"Vision model không trả về JSON hợp lệ: {cleaned[:160]}")
    try:
        obj = json.loads(cleaned[start_idx : end_idx + 1])
    except json.JSONDecodeError as exc:
        raise ReceiptExtractionError(f"Không thể phân tích JSON từ Vision model: {exc}") from exc

    if isinstance(obj, list):
        obj = {"doc_type": "bank_statement", "transactions": obj}
    if not isinstance(obj, dict):
        raise ReceiptExtractionError("Kết quả trích xuất không đúng định dạng JSON object.")

    return ExtractionPayload.model_validate(obj)


def _canonicalize_category(raw_cat: Optional[str]) -> Optional[str]:
    if not raw_cat:
        return None
    key = str(raw_cat).strip().lower()
    return _CATEGORY_MAP.get(key)


def _coerce_amount(raw_amount: Any) -> Optional[float]:
    if raw_amount is None:
        return None
    if isinstance(raw_amount, (int, float)):
        val = float(raw_amount)
        return val if val != 0 else None
    parsed = parse_vietnamese_amount(raw_amount)
    if parsed is None or parsed == 0:
        return None
    return parsed


def normalize_extracted_payload(
    payload: ExtractionPayload,
    fallback_filename: str = "",
) -> list[dict[str, Any]]:
    """Convert raw ExtractionPayload into normalized transaction dicts ready for BudgetBot."""
    today_str = today_local().isoformat()
    doc_type = (payload.doc_type or "receipt").strip().lower()
    merchant = (payload.merchant or "").strip()

    normalized: list[dict[str, Any]] = []
    for item in payload.transactions:
        amount = _coerce_amount(item.amount)
        if amount is None:
            continue

        desc = (item.description or "").strip()
        if not desc:
            desc = merchant or Path(fallback_filename).stem or "Hóa đơn chi tiêu"
        elif merchant and merchant.lower() not in desc.lower() and doc_type in ("receipt", "bank_transfer"):
            desc = f"{merchant} - {desc}"

        norm_date = normalize_date(item.date) if item.date else None
        has_explicit_date = bool(item.has_explicit_date and norm_date)
        if not norm_date:
            norm_date = today_str

        suggested_cat = _canonicalize_category(item.suggested_category)
        has_clear_total = bool(item.has_clear_total)
        desc_low = desc.lower()
        looks_like_refund = any(
            kw in desc_low
            for kw in ("hoàn tiền", "hoan tien", "refund", "credit note", "trả hàng", "tra hang", "trả lại", "tra lai")
        )
        if item.is_income is True:
            is_income = True
        elif item.is_income is False:
            is_income = False
        else:
            is_income = (
                suggested_cat == "Income"
                or (doc_type in ("bank_statement", "bank_transfer") and amount > 0)
                or (doc_type == "receipt" and amount > 0 and looks_like_refund)
            )
        if is_income:
            amount = abs(amount)
        else:
            amount = -abs(amount)

        if amount == 0:
            continue

        normalized.append(
            {
                "date": norm_date,
                "description": desc,
                "amount": amount,
                "suggested_category": suggested_cat,
                "has_explicit_date": has_explicit_date,
                "has_clear_total": has_clear_total,
                "doc_type": doc_type,
            }
        )

    # For receipt / bank_transfer, consolidate only when rows share the same sign and sum to a non-zero total
    if doc_type in ("receipt", "bank_transfer") and len(normalized) > 1:
        total_amount = sum(t["amount"] for t in normalized)
        all_positive = all(t["amount"] > 0 for t in normalized)
        all_negative = all(t["amount"] < 0 for t in normalized)
        if (all_positive or all_negative) and total_amount != 0:
            first = normalized[0]
            names = [t["description"] for t in normalized[:3]]
            summary_desc = ", ".join(names)
            if len(normalized) > 3:
                summary_desc += f" (+{len(normalized) - 3} mục)"
            if merchant and merchant.lower() not in summary_desc.lower():
                summary_desc = f"{merchant} - {summary_desc}"
            normalized = [
                {
                    "date": first["date"],
                    "description": summary_desc,
                    "amount": total_amount,
                    "suggested_category": first["suggested_category"],
                    "has_explicit_date": all(t["has_explicit_date"] for t in normalized),
                    "has_clear_total": all(t["has_clear_total"] for t in normalized),
                    "doc_type": doc_type,
                }
            ]

    return normalized


class VisionReceiptExtractor:
    """OpenAI-compatible Vision & Text LLM extractor for receipts and PDF statements."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: int = 1,
        client: Optional[Any] = None,
        enable_ocr_fallback: Optional[bool] = None,
        ocr_fn: Optional[Callable[[bytes], str]] = None,
        text_fallback_model: Optional[str] = None,
    ):
        self.base_url: Optional[str] = (
            (base_url if base_url is not None else config.vision_llm_base_url) or ""
        ).strip() or None
        self.api_key: str = (
            (api_key if api_key is not None else config.vision_llm_api_key) or ""
        ).strip()
        raw_model = (model if model is not None else config.vision_llm_model) or ""
        raw_model = raw_model.strip()

        if raw_model:
            self.model = raw_model
        elif self.base_url:
            self.model = "auto"
        else:
            self.model = "gpt-4o-mini"

        self.timeout = timeout if timeout is not None else config.vision_timeout_seconds
        self.max_retries = max_retries
        self.enable_ocr_fallback: bool = (
            config.vision_ocr_fallback if enable_ocr_fallback is None else bool(enable_ocr_fallback)
        )
        self._ocr_fn = ocr_fn
        if text_fallback_model is not None:
            self.text_fallback_model: Optional[str] = text_fallback_model.strip() or None
        else:
            rag_base = (getattr(config, "rag_llm_base_url", "") or "").strip() or None
            rag_model = (getattr(config, "rag_llm_model", "") or "").strip() or None
            self.text_fallback_model = rag_model if (rag_model and self.base_url == rag_base) else None

        self._cached_model: Optional[str] = None
        self._client = client

    @property
    def is_configured(self) -> bool:
        return bool(self._client is not None or self.base_url or self.api_key)

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.base_url and not self.api_key:
            raise ReceiptExtractionError(
                "Chưa cấu hình Vision LLM để đọc ảnh/PDF. Hãy thiết lập VISION_LLM_BASE_URL "
                "(hoặc PFM_RAG_LLM_BASE_URL / OPENAI_API_KEY) trong file .env."
            )
        from openai import OpenAI

        resolved_key = self.api_key or "local-no-key"
        kwargs: dict[str, Any] = {
            "api_key": resolved_key,
            "timeout": self.timeout,
            "max_retries": self.max_retries,
        }
        if self.base_url:
            kwargs["base_url"] = self.base_url
        self._client = OpenAI(**kwargs)
        return self._client

    def _resolve_model(self) -> str:
        if self.model and self.model.lower() != "auto":
            return self.model
        if self._cached_model:
            return self._cached_model
        try:
            client = self._get_client()
            models_resp = client.models.list()
            data = getattr(models_resp, "data", None) or []
            picked = _pick_active_model_id(data)
            if picked:
                self._cached_model = picked
                return picked
        except Exception as exc:
            logger.debug("Could not auto-detect active Vision model from %s/models: %s", self.base_url, exc)
        return "default"

    def _create_completion(self, **kwargs: Any) -> Any:
        client = self._get_client()
        raw_thinking = (getattr(config, "rag_llm_enable_thinking", "") or "").strip().lower()
        if raw_thinking in ("0", "false", "no"):
            req_kwargs = dict(kwargs)
            req_kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
            try:
                return client.chat.completions.create(**req_kwargs)
            except Exception as exc:
                msg = str(exc).lower()
                if "extra_body" in msg or "chat_template_kwargs" in msg or "400" in msg or "422" in msg:
                    logger.debug("Vision endpoint rejected chat_template_kwargs; retrying without extra_body: %s", exc)
                    return client.chat.completions.create(**kwargs)
                raise
        return client.chat.completions.create(**kwargs)

    def _call_vision_llm(self, image_data_uri: str, user_prompt: str) -> str:
        target_model = self._resolve_model()
        try:
            res = self._create_completion(
                model=target_model,
                temperature=0.1,
                messages=[
                    {"role": "system", "content": RECEIPT_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": user_prompt},
                            {"type": "image_url", "image_url": {"url": image_data_uri}},
                        ],
                    },
                ],
            )
            return (res.choices[0].message.content or "").strip()
        except ReceiptExtractionError:
            raise
        except Exception as exc:
            logger.exception("Vision LLM call failed (model=%s, base_url=%s)", target_model, self.base_url)
            raise ReceiptExtractionError(f"Lỗi khi gọi Vision LLM ({target_model}): {exc}") from exc

    def _run_ocr(self, image_bytes: bytes) -> str:
        if self._ocr_fn is not None:
            return self._ocr_fn(image_bytes)
        return extract_image_text_ocr(image_bytes)

    def _call_text_llm(self, text: str, filename: str, *, is_ocr: bool = False) -> str:
        target_model = self._resolve_model()
        if is_ocr:
            prompt = (
                f"Filename: {filename}\n"
                "The text below was extracted via OCR from a Vietnamese receipt, bank transfer screenshot, "
                "or scanned bank statement image. Minor OCR typos or diacritic/spacing glitches may appear "
                "(e.g. 'Tδng cng' -> 'Tổng cộng', 'd' -> 'đ', 'Sūa' -> 'Sữa').\n"
                "Infer the accurate merchant, item summary, date, and final grand total paid, "
                "and return ONLY valid JSON matching the schema.\n\n"
                f"--- OCR TEXT ---\n{text[:24000]}"
            )
        else:
            prompt = (
                f"Filename: {filename}\n"
                "Extract all transactions from the following Vietnamese receipt or bank statement text "
                "and return ONLY valid JSON matching the schema.\n\n"
                f"--- DOCUMENT TEXT ---\n{text[:24000]}"
            )

        candidate_models = [target_model]
        if self.text_fallback_model and self.text_fallback_model != target_model:
            candidate_models.append(self.text_fallback_model)

        last_exc: Optional[Exception] = None
        for idx, model_name in enumerate(candidate_models):
            try:
                res = self._create_completion(
                    model=model_name,
                    temperature=0.1,
                    messages=[
                        {"role": "system", "content": RECEIPT_SYSTEM_PROMPT},
                        {"role": "user", "content": prompt},
                    ],
                )
                return (res.choices[0].message.content or "").strip()
            except ReceiptExtractionError:
                raise
            except Exception as exc:
                last_exc = exc
                if idx + 1 < len(candidate_models):
                    logger.warning(
                        "Text LLM call failed (model=%s, base_url=%s): %s; retrying with fallback model '%s'.",
                        model_name,
                        self.base_url,
                        exc,
                        candidate_models[idx + 1],
                    )
                    continue
                logger.exception("Text LLM call failed (model=%s, base_url=%s)", model_name, self.base_url)
                raise ReceiptExtractionError(f"Lỗi khi gọi LLM trích xuất văn bản ({model_name}): {exc}") from exc

        raise ReceiptExtractionError(f"Lỗi khi gọi LLM trích xuất văn bản ({target_model}): {last_exc}") from last_exc

    def extract_from_image(self, data: bytes, filename: str = "receipt.jpg") -> dict[str, Any]:
        jpeg_bytes = _preprocess_image_to_jpeg_bytes(data)
        data_uri = _encode_jpeg_bytes_to_data_uri(jpeg_bytes)
        user_prompt = (
            f"Filename: {filename}. Read this Vietnamese receipt, bill, or transfer screenshot. "
            "For a receipt/bill, return 1 consolidated transaction using the final grand total (including VAT/fees, minus discounts). "
            "Return ONLY valid JSON."
        )
        try:
            raw_reply = self._call_vision_llm(data_uri, user_prompt)
            payload = _parse_extraction_json(raw_reply)
            txns = normalize_extracted_payload(payload, fallback_filename=filename)
            return {
                "doc_type": payload.doc_type,
                "source_mode": "vision_image",
                "transactions": txns,
            }
        except ReceiptExtractionError as vision_exc:
            if not (self.is_configured and self.enable_ocr_fallback and _is_ocr_fallback_eligible(vision_exc)):
                raise
            logger.warning(
                "Vision LLM failed (%s); falling back to local OCR + Text LLM for %s",
                vision_exc,
                filename,
            )
            ocr_text = self._run_ocr(jpeg_bytes)
            if len((ocr_text or "").strip()) < 6:
                raise ReceiptExtractionError(
                    f"{vision_exc} | OCR cục bộ không đọc được chữ từ ảnh này."
                ) from vision_exc
            raw_reply = self._call_text_llm(ocr_text, filename=filename, is_ocr=True)
            payload = _parse_extraction_json(raw_reply)
            txns = normalize_extracted_payload(payload, fallback_filename=filename)
            return {
                "doc_type": payload.doc_type,
                "source_mode": "vision_ocr_fallback",
                "transactions": txns,
            }

    def extract_from_pdf(self, data: bytes, filename: str = "statement.pdf") -> dict[str, Any]:
        extracted_text = extract_pdf_text(data)
        if len(extracted_text) >= 80:
            max_chars_total = 100_000
            chunk_size = 20_000
            truncated = len(extracted_text) > max_chars_total
            usable_text = extracted_text[:max_chars_total]

            if len(usable_text) <= 24_000:
                chunks = [usable_text]
            else:
                # Split on newline boundaries with a 2-line overlap so transactions are never cut mid-row
                lines = usable_text.splitlines()
                chunks = []
                cur_lines: list[str] = []
                cur_len = 0
                for line in lines:
                    line_len = len(line) + 1
                    if cur_lines and (cur_len + line_len) > chunk_size:
                        chunks.append("\n".join(cur_lines))
                        overlap = cur_lines[-2:] if len(cur_lines) >= 2 else list(cur_lines)
                        cur_lines = list(overlap)
                        cur_len = sum(len(l) + 1 for l in cur_lines)
                    cur_lines.append(line)
                    cur_len += line_len
                if cur_lines:
                    chunks.append("\n".join(cur_lines))

            all_txns: list[dict[str, Any]] = []
            detected_doc_type = "bank_statement"
            for idx, chunk in enumerate(chunks, start=1):
                chunk_name = filename if len(chunks) == 1 else f"{filename} (part {idx}/{len(chunks)})"
                raw_reply = self._call_text_llm(chunk, filename=chunk_name)
                payload = _parse_extraction_json(raw_reply)
                if idx == 1 and payload.doc_type:
                    detected_doc_type = payload.doc_type
                all_txns.extend(normalize_extracted_payload(payload, fallback_filename=filename))

            result: dict[str, Any] = {
                "doc_type": detected_doc_type,
                "source_mode": "pdf_text",
                "transactions": all_txns,
            }
            if truncated:
                result["truncated"] = True
                result["warning"] = (
                    f"Tệp PDF văn bản rất dài ({len(extracted_text):,} ký tự); "
                    f"hệ thống đã xử lý {max_chars_total:,} ký tự đầu tiên."
                )
            return result

        page_jpegs, total_pages = render_pdf_pages_to_jpeg_bytes(data, return_total=True)
        all_txns: list[dict[str, Any]] = []
        detected_doc_type = "bank_statement"
        use_ocr_mode = False
        for idx, page_jpeg in enumerate(page_jpegs, start=1):
            raw_reply: Optional[str] = None
            if not use_ocr_mode:
                page_uri = _encode_jpeg_bytes_to_data_uri(page_jpeg)
                user_prompt = (
                    f"Filename: {filename} (page {idx}/{len(page_jpegs)}). "
                    "Extract the transaction(s) on this PDF page and return ONLY valid JSON."
                )
                try:
                    raw_reply = self._call_vision_llm(page_uri, user_prompt)
                except ReceiptExtractionError as vision_exc:
                    if not (self.is_configured and self.enable_ocr_fallback and _is_ocr_fallback_eligible(vision_exc)):
                        raise
                    logger.warning(
                        "Vision LLM failed on PDF page %d/%d (%s); switching to local OCR + Text LLM for %s",
                        idx,
                        len(page_jpegs),
                        vision_exc,
                        filename,
                    )
                    use_ocr_mode = True

            if use_ocr_mode:
                ocr_text = self._run_ocr(page_jpeg)
                if len((ocr_text or "").strip()) < 6:
                    if len(page_jpegs) == 1:
                        raise ReceiptExtractionError(
                            "Vision LLM tạm thời lỗi và OCR cục bộ không đọc được chữ từ PDF scan này."
                        )
                    continue
                raw_reply = self._call_text_llm(
                    ocr_text,
                    filename=f"{filename} (page {idx}/{len(page_jpegs)})",
                    is_ocr=True,
                )

            payload = _parse_extraction_json(raw_reply or "")
            if idx == 1 and payload.doc_type:
                detected_doc_type = payload.doc_type
            all_txns.extend(normalize_extracted_payload(payload, fallback_filename=filename))

        result = {
            "doc_type": detected_doc_type,
            "source_mode": "pdf_scan_ocr_fallback" if use_ocr_mode else "pdf_scan_vision",
            "transactions": all_txns,
        }
        if total_pages > len(page_jpegs):
            result["truncated"] = True
            result["pages_processed"] = len(page_jpegs)
            result["pages_total"] = total_pages
            result["warning"] = (
                f"Tệp PDF có {total_pages} trang; hệ thống đã xử lý {len(page_jpegs)} trang đầu tiên."
            )
        return result

    def extract_from_file(self, filename: str, data: bytes) -> dict[str, Any]:
        if is_image_file(filename):
            return self.extract_from_image(data, filename=filename)
        if is_pdf_file(filename):
            return self.extract_from_pdf(data, filename=filename)
        raise ReceiptExtractionError(f"Định dạng tệp không được hỗ trợ bởi Vision extractor: {filename}")


def get_default_receipt_extractor() -> VisionReceiptExtractor:
    return VisionReceiptExtractor()
