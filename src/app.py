"""FastAPI app for BudgetBot. Runtime-agnostic."""
from contextlib import asynccontextmanager
from datetime import datetime
import math
from typing import Optional

from fastapi import FastAPI, File, Header, HTTPException, UploadFile, Depends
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
from src.nlp.predictor import predict_transaction
from src import handlers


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
    full_name: str
    username: str
    password: str

class LoginRequest(BaseModel):
    username: str
    password: str

class ChatRequest(BaseModel):
    message: str
    history: Optional[list[dict]] = None

_PURE_EXPENSE_CATEGORIES = {
    "food",
    "transport",
    "shopping",
    "utilities",
    "entertainment",
    "health",
    "subscriptions",
}


def _validate_iso_date_str(v: str) -> str:
    cleaned = str(v or "").strip()
    try:
        parsed = datetime.strptime(cleaned, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError("date must be a valid calendar date in YYYY-MM-DD format") from exc
    return parsed.strftime("%Y-%m-%d")


def _validate_nonzero_finite_amount(v: float) -> float:
    num = float(v)
    if not math.isfinite(num) or num == 0:
        raise ValueError("amount must be a finite non-zero number")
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


def _normalize_txn_sign(category: str, amount: float) -> float:
    low = str(category or "").strip().lower()
    if low == "income":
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
    original_category: Optional[str] = None
    original_confidence: Optional[str] = None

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
    transactions: list[TransactionRequest]


class CapRequest(BaseModel):
    category: str = Field(..., min_length=1)
    amount: float = Field(..., gt=0)


class GoalRequest(BaseModel):
    name: str
    target_amount: float
    target_months: int


class SimulatePurchaseRequest(BaseModel):
    item_name: str
    amount: float
    category: str = "Shopping"
    installments: int = 1


class PredictRequest(BaseModel):
    description: str
    amount: Optional[float] = None


class PredictBatchRequest(BaseModel):
    items: list[PredictRequest]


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
    """`month` format: YYYY-MM. Omit for all-time summary."""
    return handlers.handle_summary(user_id, month, userstore)


@app.get("/transactions")
def list_transactions(
    month: Optional[str] = None,
    date: Optional[str] = None,
    year: Optional[str] = None,
    category: Optional[str] = None,
    search: Optional[str] = None,
    page: Optional[int] = None,
    page_size: Optional[int] = None,
    limit: Optional[int] = None,
    offset: Optional[int] = None,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Retrieve transactions with optional filtering (date, month, year, category, search) and pagination."""
    filter_date = date or month or year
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
        "amount": _normalize_txn_sign(category, req.amount),
        "category": category,
        "confidence": confidence,
        "engine": engine,
    }
    created = userstore.add_transaction(user_id, txn)
    saved_txn = created or txn
    if rag_service is not None:
        rag_service.sync_after_create(user_id, saved_txn)
    return {"status": "created", "transaction": saved_txn}


@app.post("/transactions/batch")
def create_transaction_batch(
    req: TransactionBatchRequest,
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
            "amount": _normalize_txn_sign(cat, t_req.amount),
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
        rag_service.sync_after_batch(user_id, created_txns)
    return {"status": "created", "count": len(created_txns), "transactions": created_txns}


@app.put("/transactions/{transaction_id}")
def update_transaction(
    transaction_id: str,
    req: TransactionUpdateRequest,
    user_id: str = Depends(get_current_user),
) -> dict:
    """Update an existing transaction and record category corrections into user memory."""
    updates = {k: v for k, v in req.model_dump().items() if v is not None}
    if not updates:
        raise HTTPException(status_code=400, detail="No fields to update")

    existing = userstore.get_transaction(user_id, transaction_id) if hasattr(userstore, "get_transaction") else None
    if existing is not None and ("amount" in updates or "category" in updates):
        eff_cat = updates.get("category", existing.get("category", "Other"))
        eff_amt = float(updates.get("amount", existing.get("amount", 0.0)))
        updates["amount"] = _normalize_txn_sign(eff_cat, eff_amt)
    elif "amount" in updates and "category" in updates:
        updates["amount"] = _normalize_txn_sign(updates["category"], float(updates["amount"]))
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
        rag_service.sync_after_update(user_id, existing, result)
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
    user_id: str = Depends(get_current_user),
) -> dict:
    """Delete a transaction."""
    before = userstore.get_transaction(user_id, transaction_id) if hasattr(userstore, "get_transaction") else None
    deleted = userstore.delete_transaction(user_id, transaction_id)
    if deleted is False:
        raise HTTPException(status_code=404, detail="Transaction not found")
    if rag_service is not None:
        rag_service.sync_after_delete(user_id, before)
    return {"status": "deleted", "transaction_id": transaction_id}


@app.post("/chat")
def chat(
    request: ChatRequest,
    user_id: str = Depends(get_current_user),
) -> dict:
    try:
        return handlers.handle_chat(
            user_id,
            request.message,
            ai_client,
            userstore,
            history=request.history,
            rag_service=rag_service,
        )
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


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
    return handlers.handle_chat_transaction(
        user_id,
        request.message,
        ai_client,
        userstore,
        rag_service=rag_service,
    )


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
    return handlers.handle_coach_forecast(user_id, month, userstore)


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
    caps = caps_store.delete_cap(user_id, category)
    return {"status": "deleted", "caps": caps}


# ---- Static frontend ----
if config.serve_frontend:
    @app.get("/")
    def index() -> dict:
        return {"message": "BudgetBot API is running."}
