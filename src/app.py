"""FastAPI app for BudgetBot. Runtime-agnostic."""
from contextlib import asynccontextmanager
from datetime import datetime
import logging
import math
from typing import Literal, Optional

from fastapi import BackgroundTasks, FastAPI, File, Header, HTTPException, Query, UploadFile, Depends
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, field_validator
from starlette.concurrency import run_in_threadpool

from pfm_rag.adapters.providers import ProviderError

from src.config import config
from src.auth import (
    UsernameTakenError,
    get_current_user,
    register_user,
    login_user,
    get_user_profile,
)
from src.adapters import factory, caps as caps_store, goals as goals_store
from src.adapters.userstore import MAX_CHAT_HISTORY_MESSAGES
from src.nlp.predictor import predict_transaction
from src import handlers

logger = logging.getLogger(__name__)


@asynccontextmanager
async def _lifespan(_app: FastAPI):
    yield
    if hasattr(userstore, "close"):
        try:
            userstore.close()
        except Exception:
            pass
    try:
        from src.adapters.pg_pool import close_all_pools
        close_all_pools()
    except Exception:
        pass


app = FastAPI(title="BudgetBot API", lifespan=_lifespan)


# CORS — allow frontend to live on a different origin (CloudFront / Amplify / separate ALB).
# CORS_ORIGINS env var controls this; default '*' is permissive for hackathon.
_allowed = ["*"] if config.cors_origins == "*" else [o.strip() for o in config.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed,
    allow_credentials=False if "*" in _allowed else True,
    allow_methods=["*"],
    allow_headers=["*"],
)

ai_client = factory.make_ai()
storage = factory.make_storage()
userstore = factory.make_userstore()
rag_service = factory.make_rag(userstore)


# =====================================================================
# Pydantic request models
# =====================================================================

class RegisterRequest(BaseModel):
    full_name: str = Field(..., max_length=255)
    username: str = Field(..., max_length=100)
    password: str = Field(..., max_length=128)

class LoginRequest(BaseModel):
    username: str
    password: str

class ChatRequest(BaseModel):
    message: str
    history: Optional[list[dict]] = None

    @field_validator("message")
    @classmethod
    def _check_message(cls, v: str) -> str:
        cleaned = str(v or "").strip()
        if not cleaned:
            raise ValueError("Message cannot be empty")
        if len(cleaned) > 4000:
            raise ValueError("Message cannot exceed 4000 characters")
        return cleaned


class ChatHistorySyncRequest(BaseModel):
    tab: Literal["chat", "transaction"]
    messages: list[dict] = Field(default_factory=list, max_length=100)

_PURE_EXPENSE_CATEGORIES = {
    "food",
    "transport",
    "shopping",
    "utilities",
    "entertainment",
    "health",
    "subscriptions",
}


MAX_MONETARY_AMOUNT = 999_999_999_999.99


def _validate_iso_date_str(v: str) -> str:
    cleaned = str(v or "").strip()
    try:
        parsed = datetime.strptime(cleaned, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("date must be a valid calendar date in YYYY-MM-DD format") from exc
    return parsed.strftime("%Y-%m-%d")


def _validate_month_or_year_param(v: Optional[str], *, allow_year: bool = False) -> Optional[str]:
    if v is None:
        return None
    cleaned = str(v).strip()
    if not cleaned:
        return None
    if allow_year and len(cleaned) == 4 and cleaned.isdigit():
        return cleaned
    try:
        parsed = datetime.strptime(cleaned, "%Y-%m")
        if len(cleaned) != 7:
            raise ValueError("Expected YYYY-MM")
        return parsed.strftime("%Y-%m")
    except ValueError as exc:
        hint = "YYYY-MM or YYYY" if allow_year else "YYYY-MM"
        raise HTTPException(status_code=400, detail=f"Invalid month format; expected {hint}") from exc


def _validate_date_param(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    cleaned = str(v).strip()
    if not cleaned:
        return None
    try:
        return _validate_iso_date_str(cleaned)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _validate_year_param(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    cleaned = str(v).strip()
    if not cleaned:
        return None
    if len(cleaned) != 4 or not cleaned.isdigit() or not (1900 <= int(cleaned) <= 2100):
        raise HTTPException(status_code=400, detail="Invalid year format; expected YYYY")
    return cleaned


def _validate_positive_finite_amount(v: float) -> float:
    num = float(v)
    if not math.isfinite(num) or num <= 0 or num > MAX_MONETARY_AMOUNT:
        raise ValueError(f"amount must be a finite number between 0 and {MAX_MONETARY_AMOUNT:,.2f}")
    return num


def _validate_nonzero_finite_amount(v: float) -> float:
    num = float(v)
    if not math.isfinite(num) or num == 0 or abs(num) > MAX_MONETARY_AMOUNT:
        raise ValueError(f"amount must be a finite non-zero number within ±{MAX_MONETARY_AMOUNT:,.2f}")
    return num


def _canonicalize_api_category(v: Optional[str], *, allow_uncategorized: bool) -> Optional[str]:
    if v is None:
        return None
    cleaned = v.strip()
    low = cleaned.lower()
    if allow_uncategorized and low in ("", "uncategorized", "none"):
        return "uncategorized"
    canon = handlers.CATEGORY_CANONICAL.get(low)
    if not canon:
        raise ValueError(f"Unsupported category: {cleaned}")
    return canon


def _normalize_txn_sign(category: str, amount: float, is_refund: bool = False) -> float:
    low = str(category or "").strip().lower()
    if low == "income":
        return abs(amount)
    if is_refund and amount > 0:
        return abs(amount)
    if low in _PURE_EXPENSE_CATEGORIES:
        return -abs(amount)
    return amount


class TransactionRequest(BaseModel):
    date: str
    description: str
    amount: float
    category: Optional[str] = "uncategorized"
    confidence: Optional[str] = "high"
    engine: Optional[str] = None
    is_refund: Optional[bool] = False
    original_category: Optional[str] = None
    original_confidence: Optional[str] = None

    @field_validator("description")
    @classmethod
    def _check_description(cls, v: str) -> str:
        cleaned = str(v or "").strip()
        if not cleaned:
            raise ValueError("Transaction description cannot be empty")
        if len(cleaned) > 500:
            raise ValueError("Transaction description cannot exceed 500 characters")
        return cleaned

    @field_validator("date")
    @classmethod
    def _check_date(cls, v: str) -> str:
        return _validate_iso_date_str(v)

    @field_validator("amount")
    @classmethod
    def _check_amount(cls, v: float) -> float:
        return _validate_nonzero_finite_amount(v)

    @field_validator("category")
    @classmethod
    def _check_category(cls, v: Optional[str]) -> Optional[str]:
        return _canonicalize_api_category(v, allow_uncategorized=True) if v is not None else "uncategorized"


class TransactionUpdateRequest(BaseModel):
    date: Optional[str] = None
    description: Optional[str] = None
    amount: Optional[float] = None
    category: Optional[str] = None
    confidence: Optional[str] = None
    engine: Optional[str] = None
    is_refund: Optional[bool] = None

    @field_validator("description")
    @classmethod
    def _check_description(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = str(v).strip()
        if not cleaned:
            raise ValueError("Transaction description cannot be empty")
        if len(cleaned) > 500:
            raise ValueError("Transaction description cannot exceed 500 characters")
        return cleaned

    @field_validator("date")
    @classmethod
    def _check_date(cls, v: Optional[str]) -> Optional[str]:
        return _validate_iso_date_str(v) if v is not None else None

    @field_validator("amount")
    @classmethod
    def _check_amount(cls, v: Optional[float]) -> Optional[float]:
        return _validate_nonzero_finite_amount(v) if v is not None else None

    @field_validator("category")
    @classmethod
    def _check_category(cls, v: Optional[str]) -> Optional[str]:
        return _canonicalize_api_category(v, allow_uncategorized=False) if v is not None else None

class TransactionBatchRequest(BaseModel):
    transactions: list[TransactionRequest] = Field(..., min_length=1, max_length=500)


class CapRequest(BaseModel):
    category: str = Field(..., min_length=1)
    amount: float = Field(..., gt=0)

    @field_validator("category")
    @classmethod
    def _check_category(cls, v: str) -> str:
        canon = _canonicalize_api_category(v, allow_uncategorized=False)
        if not canon or canon.lower() in ("income", "transfer"):
            raise ValueError("Budget cap category must be a valid expense category (cannot be Income or Transfer)")
        return canon

    @field_validator("amount")
    @classmethod
    def _check_amount(cls, v: float) -> float:
        return _validate_positive_finite_amount(v)


class GoalRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    target_amount: float = Field(..., gt=0)
    target_months: int = Field(..., ge=1, le=600)

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        cleaned = str(v or "").strip()
        if not cleaned:
            raise ValueError("Goal name cannot be empty")
        return cleaned

    @field_validator("target_amount")
    @classmethod
    def _check_target_amount(cls, v: float) -> float:
        return _validate_positive_finite_amount(v)


class SimulatePurchaseRequest(BaseModel):
    item_name: str = Field(..., min_length=1, max_length=255)
    amount: float = Field(..., gt=0)
    category: str = "Shopping"
    installments: int = Field(default=1, ge=1, le=60)

    @field_validator("item_name")
    @classmethod
    def _check_item_name(cls, v: str) -> str:
        cleaned = str(v or "").strip()
        if not cleaned:
            raise ValueError("Item name cannot be empty")
        return cleaned

    @field_validator("amount")
    @classmethod
    def _check_amount(cls, v: float) -> float:
        return _validate_positive_finite_amount(v)

    @field_validator("category")
    @classmethod
    def _check_category(cls, v: str) -> str:
        canon = _canonicalize_api_category(v, allow_uncategorized=False)
        if not canon or canon.lower() == "income":
            raise ValueError("Simulated purchase category must be a valid expense category")
        return canon


class PredictRequest(BaseModel):
    description: str = Field(..., max_length=500)
    amount: Optional[float] = None


class PredictBatchRequest(BaseModel):
    items: list[PredictRequest] = Field(..., min_length=1, max_length=500)


# =====================================================================
# Auth routes (public — no JWT required)
# =====================================================================

@app.post("/register")
def register(req: RegisterRequest) -> dict:
    """Create a new user account directly in PostgreSQL."""
    try:
        return register_user(req.full_name, req.username, req.password)
    except UsernameTakenError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/login")
def login(req: LoginRequest) -> dict:
    """Authenticate and return an RFC 7519 standard JWT access token."""
    return login_user(req.username, req.password)


@app.get("/profile")
def profile(user_id: str = Depends(get_current_user)) -> dict:
    """Return the current user's profile."""
    user = get_user_profile(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    return user


# =====================================================================
# Health check (public)
# =====================================================================

@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "backends": {
            "ai": config.ai_backend,
            "storage": config.storage_backend,
            "userstore": config.userstore_backend,
        },
        "rag": rag_service.health_info() if rag_service else {"enabled": False},
        "vision": {
            "configured": bool(config.vision_llm_base_url or config.vision_llm_api_key),
            "model": config.vision_llm_model or ("auto" if config.vision_llm_base_url else "gpt-4o-mini"),
        },
    }


def _predict_with_user_memory(user_id: str, description: str, amount: Optional[float] = None) -> dict:
    """Check user's personal category overrides first, then run NLP prediction."""
    if user_id and hasattr(userstore, "lookup_category_override"):
        try:
            override = userstore.lookup_category_override(user_id, description)
            if override and override.get("category"):
                return {
                    "category": override["category"],
                    "confidence": 0.99,
                    "confidence_level": "high",
                    "engine": "user_memory",
                }
        except Exception:
            pass
    return predict_transaction(
        description=description,
        amount=amount,
        allow_llm_fallback=config.nlp_llm_low_conf_fallback,
    )


@app.post("/predict")
def predict_endpoint(
    req: PredictRequest,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Predict transaction category, confidence score, and confidence_level using user memory + trained NLP module."""
    return _predict_with_user_memory(user_id=user_id, description=req.description, amount=req.amount)


@app.post("/predict/batch")
def predict_batch_endpoint(
    req: PredictBatchRequest,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Predict categories for a batch of transactions in a single request."""
    predictions = [
        _predict_with_user_memory(user_id=user_id, description=item.description, amount=item.amount)
        for item in req.items
    ]
    return {"predictions": predictions, "count": len(predictions)}


# =====================================================================
# Protected routes — require JWT
# =====================================================================

_UPLOAD_CHUNK_SIZE = 1024 * 1024  # 1 MB


async def _read_upload_bounded(file: UploadFile, max_bytes: int) -> bytes:
    """Read an uploaded file in chunks and reject with 413 as soon as it exceeds max_bytes."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=413,
                detail=f"Tệp vượt quá dung lượng tối đa {config.upload_max_file_mb}MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


@app.post("/upload")
async def upload(
    file: UploadFile = File(...),
    auto_commit: bool = True,
    user_id: str = Depends(get_current_user),
) -> dict:
    max_bytes = max(1, config.upload_max_file_mb) * 1024 * 1024
    data = await _read_upload_bounded(file, max_bytes)
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")
    return await run_in_threadpool(
        handlers.handle_upload,
        user_id=user_id,
        filename=file.filename or "statement.csv",
        data=data,
        ai_client=ai_client,
        storage=storage,
        userstore=userstore,
        auto_commit=auto_commit,
        rag_service=rag_service,
    )


@app.post("/upload/batch")
async def upload_batch(
    files: list[UploadFile] = File(...),
    auto_commit: bool = False,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Process multiple statements or receipt images in a single batch without failing the whole batch on one bad file."""
    if not files:
        raise HTTPException(status_code=400, detail="No files provided")

    max_bytes = max(1, config.upload_max_file_mb) * 1024 * 1024
    results = []
    errors = []
    all_transactions = []
    needs_review = []
    total_parsed = 0
    total_inserted = 0

    for item in files:
        fname = item.filename or "receipt.jpg"
        try:
            data = await _read_upload_bounded(item, max_bytes)
        except HTTPException as exc:
            errors.append({"filename": fname, "error": str(exc.detail)})
            continue
        if not data:
            errors.append({"filename": fname, "error": "Empty file"})
            continue

        try:
            res = await run_in_threadpool(
                handlers.handle_upload,
                user_id=user_id,
                filename=fname,
                data=data,
                ai_client=ai_client,
                storage=storage,
                userstore=userstore,
                auto_commit=auto_commit,
                rag_service=rag_service,
            )
        except Exception as exc:
            errors.append({"filename": fname, "error": str(exc) or "Upload failed"})
            continue
        results.append(res)
        if res.get("status") == "FAILED" or res.get("error"):
            errors.append({"filename": fname, "error": res.get("error") or res.get("error_message") or "Upload failed"})
        else:
            txns = res.get("all_transactions") or []
            all_transactions.extend(txns)
            needs_review.extend(res.get("needs_review") or [])
            total_parsed += int(res.get("rows_parsed", len(txns)))
            total_inserted += int(res.get("rows_inserted", 0))

    if errors and not all_transactions:
        batch_status = "FAILED"
    elif errors:
        batch_status = "PARTIAL"
    else:
        batch_status = "COMPLETED"

    return {
        "status": batch_status,
        "files_total": len(files),
        "files_succeeded": len(files) - len(errors),
        "files_failed": len(errors),
        "rows_parsed": total_parsed,
        "rows_inserted": total_inserted,
        "all_transactions": all_transactions,
        "needs_review": needs_review,
        "errors": errors,
        "results": results,
    }


@app.get("/upload/status/{job_id}")
def upload_status(
    job_id: str,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Check the status of an async upload processing job."""
    return handlers.handle_upload_status(user_id, job_id, userstore)


@app.get("/summary")
def summary(
    month: Optional[str] = None,
    user_id: str = Depends(get_current_user),
) -> dict:
    """`month` format: YYYY-MM or YYYY. Omit for all-time summary."""
    valid_month = _validate_month_or_year_param(month, allow_year=True)
    return handlers.handle_summary(user_id, valid_month, userstore)


@app.get("/transactions")
def list_transactions(
    month: Optional[str] = None,
    date: Optional[str] = None,
    year: Optional[str] = None,
    category: Optional[str] = None,
    search: Optional[str] = None,
    page: Optional[int] = Query(default=None, ge=1),
    page_size: Optional[int] = Query(default=None, ge=1, le=500),
    limit: Optional[int] = Query(default=None, ge=1, le=500),
    offset: Optional[int] = Query(default=None, ge=0),
    user_id: str = Depends(get_current_user),
) -> dict:
    """Retrieve transactions with optional filtering (date, month, year, category, search) and pagination."""
    valid_date = _validate_date_param(date)
    valid_month = _validate_month_or_year_param(month, allow_year=True)
    valid_year = _validate_year_param(year)
    filter_date = valid_date or valid_month or valid_year
    return handlers.handle_list_transactions(
        user_id=user_id,
        month=filter_date,
        category=category,
        page=page,
        page_size=page_size,
        limit=limit,
        offset=offset,
        userstore=userstore,
        search=search,
    )


@app.get("/transactions/{transaction_id}")
def get_transaction(
    transaction_id: str,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Retrieve details of a single transaction by ID."""
    if hasattr(userstore, "get_transaction"):
        txn = userstore.get_transaction(user_id, transaction_id)
    else:
        all_txns = userstore.list_transactions(user_id)
        txn = next((t for t in all_txns if str(t.get("id")) == str(transaction_id)), None)

    if not txn:
        raise HTTPException(status_code=404, detail="Transaction not found")
    return {"transaction": txn}


@app.post("/transactions", status_code=201)
def create_transaction(
    req: TransactionRequest,
    background_tasks: BackgroundTasks,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Manually add a single transaction, auto-categorized by AI if category is omitted."""
    if req.category and req.category.strip().lower() not in ("uncategorized", "", "none"):
        category = req.category.strip()
        confidence = req.confidence or "high"
        engine = req.engine or "user_input"
    else:
        cat_result = handlers.categorize_for_user(
            user_id=user_id,
            description=req.description,
            amount=req.amount,
            date=req.date,
            ai_client=ai_client,
            userstore=userstore,
        )
        category = cat_result["category"]
        confidence = cat_result.get("confidence_level", cat_result.get("confidence", "high"))
        engine = cat_result.get("engine", "nlp_ml")

    txn = {
        "date": req.date,
        "description": req.description,
        "amount": _normalize_txn_sign(category, req.amount, is_refund=bool(req.is_refund)),
        "category": category,
        "confidence": confidence,
        "engine": engine,
    }
    created = userstore.add_transaction(user_id, txn)
    saved_txn = created or txn
    if rag_service is not None:
        background_tasks.add_task(rag_service.sync_after_create, user_id, saved_txn)
    return {"status": "created", "transaction": saved_txn}


@app.post("/transactions/batch")
def create_transaction_batch(
    req: TransactionBatchRequest,
    background_tasks: BackgroundTasks,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Manually add multiple transactions atomically (e.g. from manual review)."""
    prepared_txns = []
    feedback_items = []
    for t_req in req.transactions:
        cat = t_req.category if (t_req.category and t_req.category.lower() not in ("uncategorized", "none", "")) else "Other"
        txn = {
            "date": t_req.date,
            "description": t_req.description,
            "amount": _normalize_txn_sign(cat, t_req.amount, is_refund=bool(t_req.is_refund)),
            "category": cat,
            "confidence": t_req.confidence or "high",
            "engine": t_req.engine or "user_confirmed",
        }
        prepared_txns.append(txn)
        orig_cat = (t_req.original_category or "").strip()
        orig_conf = (t_req.original_confidence or "").strip().lower()
        cat_changed = bool(orig_cat and txn["category"] and orig_cat != txn["category"].strip())
        low_conf_confirmed = orig_conf in ("low", "medium") and str(txn["confidence"]).lower() == "high"
        if cat_changed or low_conf_confirmed:
            feedback_items.append((t_req.description, txn["category"], orig_cat or txn["category"]))

    if hasattr(userstore, "add_transactions_batch"):
        created_txns = userstore.add_transactions_batch(user_id, prepared_txns)
    else:
        created_txns = []
        for txn in prepared_txns:
            res = userstore.add_transaction(user_id, txn)
            created_txns.append(res or txn)

    for desc, corrected_cat, orig_cat in feedback_items:
        handlers.record_category_feedback(
            userstore=userstore,
            user_id=user_id,
            description=desc,
            corrected_category=corrected_cat,
            original_category=orig_cat,
        )

    if rag_service is not None and created_txns:
        background_tasks.add_task(rag_service.sync_after_batch, user_id, created_txns)
    return {"status": "created", "count": len(created_txns), "transactions": created_txns}


@app.put("/transactions/{transaction_id}")
def update_transaction(
    transaction_id: str,
    req: TransactionUpdateRequest,
    background_tasks: BackgroundTasks,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Update an existing transaction and record category corrections into user memory."""
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    existing = userstore.get_transaction(user_id, transaction_id) if hasattr(userstore, "get_transaction") else None
    raw_is_refund = updates.pop("is_refund", None)
    if existing is not None and ("amount" in updates or "category" in updates):
        prev_cat_low = str(existing.get("category", "")).strip().lower()
        prev_amt = float(existing.get("amount", 0.0) or 0.0)
        eff_cat = updates.get("category", existing.get("category", "Other"))
        eff_cat_low = str(eff_cat).strip().lower()
        eff_amt = float(updates.get("amount", prev_amt))
        if raw_is_refund is not None:
            is_refund_flag = bool(raw_is_refund)
        else:
            is_refund_flag = (
                prev_cat_low in _PURE_EXPENSE_CATEGORIES
                and eff_cat_low == prev_cat_low
                and prev_amt > 0
                and eff_amt > 0
            )
        if (
            "amount" not in updates
            and prev_cat_low == "income"
            and eff_cat_low == "other"
            and eff_amt > 0
            and not is_refund_flag
        ):
            eff_amt = -abs(eff_amt)
        updates["amount"] = _normalize_txn_sign(eff_cat, eff_amt, is_refund=is_refund_flag)
    elif "amount" in updates and "category" in updates:
        updates["amount"] = _normalize_txn_sign(
            updates["category"], float(updates["amount"]), is_refund=bool(raw_is_refund)
        )
    category_changed = (
        existing is not None
        and "category" in updates
        and updates["category"] != existing.get("category")
    )
    low_conf_confirmed = (
        existing is not None
        and str(existing.get("confidence", "")).lower() in ("low", "medium")
        and str(updates.get("confidence", "")).lower() == "high"
    )
    should_teach_memory = category_changed or low_conf_confirmed
    if should_teach_memory:
        updates.setdefault("confidence", "high")
        updates.setdefault("engine", "user_confirmed")

    result = userstore.update_transaction(user_id, transaction_id, updates)
    if not result:
        raise HTTPException(status_code=404, detail="Transaction not found")

    if should_teach_memory:
        learned_cat = updates.get("category") or existing.get("category")
        if learned_cat:
            handlers.record_category_feedback(
                userstore=userstore,
                user_id=user_id,
                description=updates.get("description") or existing.get("description", ""),
                corrected_category=learned_cat,
                original_category=existing.get("category"),
            )
    if rag_service is not None:
        background_tasks.add_task(rag_service.sync_after_update, user_id, existing, result)
    return {"status": "updated", "transaction": result}


@app.get("/nlp/overrides")
def list_nlp_overrides(user_id: str = Depends(get_current_user)) -> dict:
    """List personal category overrides learned from the current user's edits."""
    if not hasattr(userstore, "list_category_overrides"):
        return {"overrides": []}
    return {"overrides": userstore.list_category_overrides(user_id)}


@app.delete("/nlp/overrides/{override_id}")
def delete_nlp_override(
    override_id: str,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Delete a learned personal category override rule."""
    if not hasattr(userstore, "delete_category_override"):
        raise HTTPException(status_code=404, detail="Override not found")
    deleted = userstore.delete_category_override(user_id, override_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Override not found")
    return {"status": "deleted", "override_id": override_id}


@app.delete("/transactions/{transaction_id}")
def delete_transaction(
    transaction_id: str,
    background_tasks: BackgroundTasks,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Delete a transaction."""
    before = userstore.get_transaction(user_id, transaction_id) if hasattr(userstore, "get_transaction") else None
    deleted = userstore.delete_transaction(user_id, transaction_id)
    if deleted is False:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if rag_service is not None:
        background_tasks.add_task(rag_service.sync_after_delete, user_id, before)
    return {"status": "deleted", "transaction_id": transaction_id}


def _build_txn_bot_bubble(res: dict) -> dict:
    st = str(res.get("status") or "").strip().lower()
    if st in ("saved", "updated", "deleted"):
        return {
            "sender": "bot",
            "text": res.get("message") or "",
            "status": st,
            "transaction": res.get("transaction"),
            "previous": res.get("previous"),
        }
    if st == "clarify_direction":
        return {
            "sender": "bot",
            "text": res.get("detail") or "",
            "status": "clarify_direction",
            "draft": res.get("draft"),
        }
    if st == "batch_preview":
        return {
            "sender": "bot",
            "text": res.get("message") or "",
            "status": "batch_preview",
            "items": res.get("items") or [],
            "saving": False,
        }
    if st == "ambiguous":
        return {
            "sender": "bot",
            "text": res.get("detail") or "",
            "status": "ambiguous",
            "action": res.get("action"),
            "candidates": res.get("candidates") or [],
            "updates": res.get("updates"),
        }
    return {
        "sender": "bot",
        "text": res.get("detail") or res.get("message") or "",
        "status": "error",
    }


@app.get("/chat/history")
def get_chat_history(
    tab: Optional[Literal["chat", "transaction"]] = None,
    limit: int = Query(default=MAX_CHAT_HISTORY_MESSAGES, ge=1, le=MAX_CHAT_HISTORY_MESSAGES),
    user_id: str = Depends(get_current_user),
) -> dict:
    """Return persisted chat messages (up to 30 most recent per tab) for the authenticated user."""
    if not hasattr(userstore, "list_chat_history"):
        if tab is not None:
            return {"tab": tab, "messages": [], "max_messages": MAX_CHAT_HISTORY_MESSAGES}
        return {"chat": [], "transaction": [], "max_messages": MAX_CHAT_HISTORY_MESSAGES}

    if tab is not None:
        return {
            "tab": tab,
            "messages": userstore.list_chat_history(user_id, tab, limit=limit),
            "max_messages": MAX_CHAT_HISTORY_MESSAGES,
        }
    return {
        "chat": userstore.list_chat_history(user_id, "chat", limit=limit),
        "transaction": userstore.list_chat_history(user_id, "transaction", limit=limit),
        "max_messages": MAX_CHAT_HISTORY_MESSAGES,
    }


@app.put("/chat/history")
def sync_chat_history(
    req: ChatHistorySyncRequest,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Sync in-place chat state changes (e.g. batch_preview -> batch_saved) capped at 30 messages."""
    if not hasattr(userstore, "replace_chat_history"):
        return {"tab": req.tab, "messages": [], "max_messages": MAX_CHAT_HISTORY_MESSAGES}
    saved = userstore.replace_chat_history(
        user_id,
        req.tab,
        req.messages,
        max_messages=MAX_CHAT_HISTORY_MESSAGES,
    )
    return {"tab": req.tab, "messages": saved, "max_messages": MAX_CHAT_HISTORY_MESSAGES}


@app.delete("/chat/history")
def delete_chat_history(
    tab: Optional[Literal["chat", "transaction"]] = None,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Clear persisted chat messages for one tab or both tabs."""
    deleted = 0
    if hasattr(userstore, "clear_chat_history"):
        deleted = userstore.clear_chat_history(user_id, tab=tab)
    return {"status": "cleared", "tab": tab or "all", "deleted": deleted}


@app.post("/chat")
def chat(
    request: ChatRequest,
    user_id: str = Depends(get_current_user),
) -> dict:
    eff_history = request.history
    if eff_history:
        eff_history = eff_history[-20:]
    elif hasattr(userstore, "list_chat_history"):
        try:
            stored = userstore.list_chat_history(user_id, "chat", limit=20)
            eff_history = [
                {
                    "role": "user" if m.get("sender") == "user" else "assistant",
                    "content": m.get("text") or "",
                }
                for m in stored
                if m.get("status") != "error" and (m.get("text") or "").strip()
            ]
        except Exception as exc:
            logger.warning("Failed to load fallback chat history for user '%s': %s", user_id, exc)
            eff_history = None
    try:
        res = handlers.handle_chat(
            user_id,
            request.message,
            ai_client,
            userstore,
            history=eff_history,
            rag_service=rag_service,
        )
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    if hasattr(userstore, "append_chat_messages"):
        try:
            userstore.append_chat_messages(
                user_id,
                "chat",
                [
                    {"sender": "user", "text": request.message},
                    {
                        "sender": "bot",
                        "text": res.get("reply") or "",
                        "metrics": res.get("metrics"),
                        "summaryCards": res.get("summary_cards") or [],
                        "suggestedActions": res.get("suggested_actions") or [],
                    },
                ],
                max_messages=MAX_CHAT_HISTORY_MESSAGES,
            )
        except Exception as exc:
            logger.warning("Failed to persist chat messages for user '%s': %s", user_id, exc)
    return res


@app.get("/chat/suggestions")
def chat_suggestions(
    lang: str = "vi",
    user_id: str = Depends(get_current_user),
) -> dict:
    """Return personalized investigative prompt chips derived from the user's real financial signals."""
    if rag_service is not None:
        return {"suggestions": rag_service.get_dynamic_suggestions(user_id, lang=lang)}
    is_en = str(lang or "vi").strip().lower().startswith("en")
    defaults = (
        [
            {"text": "Top 5 expenses this quarter", "tag": "top_n"},
            {"text": "Weekend vs weekday spending?", "tag": "habit"},
            {"text": "Coffee / milk tea (last 3 months)", "tag": "semantic"},
            {"text": "Food over 500k last week?", "tag": "filter"},
        ]
        if is_en
        else [
            {"text": "Top 5 khoản chi lớn nhất quý này", "tag": "top_n"},
            {"text": "Cuối tuần hay ngày thường chi nhiều hơn?", "tag": "habit"},
            {"text": "3 tháng gần đây chi cà phê / trà sữa?", "tag": "semantic"},
            {"text": "Tuần rồi có khoản Ăn uống trên 500k?", "tag": "filter"},
        ]
    )
    return {"suggestions": defaults}


@app.post("/chat/transaction")
def chat_transaction(
    request: ChatRequest,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Accept a free-form transaction description and store it."""
    res = handlers.handle_chat_transaction(
        user_id,
        request.message,
        ai_client,
        userstore,
        rag_service=rag_service,
    )
    if hasattr(userstore, "append_chat_messages"):
        try:
            userstore.append_chat_messages(
                user_id,
                "transaction",
                [
                    {"sender": "user", "text": request.message},
                    _build_txn_bot_bubble(res),
                ],
                max_messages=MAX_CHAT_HISTORY_MESSAGES,
            )
        except Exception as exc:
            logger.warning("Failed to persist transaction chat for user '%s': %s", user_id, exc)
    return res


@app.get("/coach")
def get_coach_insights(
    lang: str = "vi",
    user_id: str = Depends(get_current_user),
) -> dict:
    """Get AI generated budget insights for the user."""
    return handlers.handle_coach(user_id, ai_client, userstore, rag_service=rag_service, lang=lang)


@app.get("/rag/anomalies")
def rag_anomalies(
    period: Optional[str] = None,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Detect statistical spending outliers (Z-score) for the current user."""
    if rag_service is None:
        raise HTTPException(status_code=503, detail="RAG service is disabled")
    try:
        anomalies = rag_service.get_anomalies(user_id, period=period)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"user_id": user_id, "period": period, "anomalies": anomalies}


@app.post("/rag/reindex")
def rag_reindex(user_id: str = Depends(get_current_user)) -> dict:
    """Rebuild ChromaDB vector chunks from the authoritative relational store for the current user."""
    if rag_service is None:
        raise HTTPException(status_code=503, detail="RAG service is disabled")
    try:
        chunks_indexed = rag_service.reindex_user(user_id)
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {"status": "ok", "user_id": user_id, "chunks_indexed": chunks_indexed}


@app.get("/coach/forecast")
def get_coach_forecast(
    month: Optional[str] = None,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Get deterministic run-rate spending forecast, cap risks, leaks, and anomalies."""
    valid_month = _validate_month_or_year_param(month, allow_year=False)
    try:
        return handlers.handle_coach_forecast(user_id, valid_month, userstore)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/coach/goal-plan")
def plan_coach_goal(
    req: GoalRequest,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Calculate feasibility and suggested category caps for a savings goal."""
    try:
        return handlers.handle_coach_goal_plan(
            user_id=user_id,
            name=req.name,
            target_amount=req.target_amount,
            target_months=req.target_months,
            userstore=userstore,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.post("/coach/simulate-purchase")
def simulate_coach_purchase(
    req: SimulatePurchaseRequest,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Simulate financial impact of a planned purchase."""
    try:
        return handlers.handle_coach_simulate_purchase(
            user_id=user_id,
            item_name=req.item_name,
            amount=req.amount,
            category=req.category,
            installments=req.installments,
            userstore=userstore,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.get("/coach/goals")
def list_coach_goals(user_id: str = Depends(get_current_user)) -> dict:
    """List user's saved savings goals."""
    return {"goals": goals_store.list_goals(user_id)}


@app.post("/coach/goals", status_code=201)
def create_coach_goal(
    req: GoalRequest,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Save a new savings goal."""
    try:
        goal = goals_store.create_goal(
            user_id=user_id,
            name=req.name,
            target_amount=req.target_amount,
            target_months=req.target_months,
        )
        return {"status": "created", "goal": goal}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))


@app.delete("/coach/goals/{goal_id}")
def delete_coach_goal(
    goal_id: str,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Delete a saved savings goal."""
    deleted = goals_store.delete_goal(user_id, goal_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Goal not found")
    return {"status": "deleted", "goal_id": goal_id}


@app.get("/caps")
def get_user_caps(user_id: str = Depends(get_current_user)) -> dict:
    """Get the user's active budget caps."""
    caps = caps_store.get_caps(user_id)
    return {"caps": caps}


@app.post("/caps")
def set_user_cap(
    req: CapRequest,
    user_id: str = Depends(get_current_user)
) -> dict:
    """Set or update a budget cap."""
    caps = caps_store.set_cap(user_id, req.category, req.amount)
    return {"status": "updated", "caps": caps}


@app.delete("/caps/{category}")
def remove_user_cap(
    category: str,
    user_id: str = Depends(get_current_user)
) -> dict:
    """Delete a budget cap."""
    canon = handlers.CATEGORY_CANONICAL.get(category.strip().lower(), category.strip())
    caps = caps_store.delete_cap(user_id, canon)
    return {"status": "deleted", "caps": caps}


# ---- Static frontend ----
if config.serve_frontend:
    @app.get("/")
    def index() -> dict:
        return {"message": "BudgetBot API is running."}
