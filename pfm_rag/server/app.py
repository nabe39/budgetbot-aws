"""
Optional FastAPI Service Layer for BudgetBot PFM RAG.
Implements ADR 0006: Exposes REST API endpoints for Node.js, Next.js, and mobile clients.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
import hmac
import logging
import os
import threading
from typing import AsyncIterator, Dict, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from pfm_rag.adapters.db import (
    DatabaseAdapter,
    PostgreSQLDatabaseAdapter,
    SQLiteDatabaseAdapter,
)
from pfm_rag.adapters.providers import (
    EmbeddingProvider,
    LangChainLLMProvider,
    MockEmbeddingProvider,
    OpenAIEmbeddingProvider,
    ProviderError,
    SentenceTransformerEmbeddingProvider,
)
from pfm_rag.adapters.vector import ChromaVectorAdapter
from pfm_rag.engine import BudgetRAGEngine
from pfm_rag.ingestion.csv_importer import BankCSVImporter
from pfm_rag.schema import AnomalyReport, BudgetResponse, Transaction

logger = logging.getLogger(__name__)

try:
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:
    pass


class SyncRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)
    transactions: List[Transaction] = Field(..., max_length=2000)


class SyncResponse(BaseModel):
    synced_count: int
    message: str


class CSVImportRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)
    csv_content: str = Field(min_length=1, max_length=5_000_000)
    default_wallet: str = Field(default="Tài khoản ngân hàng", max_length=128)


class ChatMessage(BaseModel):
    role: str = Field(max_length=32)
    content: str = Field(max_length=4000)


class ChatRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)
    question: str = Field(min_length=1, max_length=4000)
    history: Optional[List[ChatMessage]] = Field(default=None, max_length=50)


class CategoryCorrectionRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=128)
    transaction_id: str = Field(min_length=1, max_length=128)
    new_category: str = Field(min_length=1, max_length=64)
    old_category: Optional[str] = Field(default=None, max_length=64)


def _build_default_engine() -> BudgetRAGEngine:
    pg_dsn = os.getenv("PFM_RAG_POSTGRES_DSN") or os.getenv("DATABASE_URL")
    db_path = os.getenv("PFM_RAG_DB_PATH", "./data/pfm_rag.db")
    chroma_dir = os.getenv("PFM_RAG_CHROMA_DIR", "./data/chroma")
    emb_backend = os.getenv("PFM_RAG_EMBEDDING_PROVIDER", "").strip().lower()
    allow_mock = os.getenv("PFM_RAG_ALLOW_MOCK", "true").strip().lower() not in (
        "0",
        "false",
        "no",
    )

    db_adapter: DatabaseAdapter
    if pg_dsn:
        pg_table = os.getenv("PFM_RAG_PG_TABLE", "pfm_rag_transactions")
        db_adapter = PostgreSQLDatabaseAdapter(dsn=pg_dsn, table_name=pg_table)
    else:
        db_adapter = SQLiteDatabaseAdapter(db_path=db_path)

    has_openai = bool(os.getenv("OPENAI_API_KEY"))
    emb_base_url = (os.getenv("PFM_RAG_EMBEDDING_BASE_URL") or "").strip()
    emb_device = (os.getenv("PFM_RAG_EMBEDDING_DEVICE") or "").strip() or None
    embedding_provider: EmbeddingProvider
    if emb_backend == "local":
        local_model = (
            (os.getenv("PFM_RAG_EMBEDDING_MODEL") or "").strip()
            or SentenceTransformerEmbeddingProvider.DEFAULT_MODEL
        )
        embedding_provider = SentenceTransformerEmbeddingProvider(
            model_name=local_model,
            device=emb_device,
        )
    elif emb_base_url or has_openai:
        embedding_provider = OpenAIEmbeddingProvider()
    elif allow_mock:
        embedding_provider = MockEmbeddingProvider()
    else:
        raise ValueError(
            "OPENAI_API_KEY, PFM_RAG_EMBEDDING_BASE_URL, or PFM_RAG_EMBEDDING_PROVIDER=local "
            "is required when PFM_RAG_ALLOW_MOCK is disabled."
        )

    vector_adapter = ChromaVectorAdapter(
        embedding_provider=embedding_provider,
        persist_directory=chroma_dir if chroma_dir and chroma_dir != ":memory:" else None,
    )

    return BudgetRAGEngine(
        db_adapter=db_adapter,
        vector_adapter=vector_adapter,
        embedding_provider=embedding_provider,
        allow_mock_fallback=allow_mock,
    )


def _parse_cors_origins(cors_origins: Optional[List[str]] = None) -> List[str]:
    if cors_origins is not None:
        return cors_origins
    raw = os.getenv("PFM_RAG_CORS_ORIGINS", "http://localhost:3000,http://localhost:5173")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def create_app(
    engine: Optional[BudgetRAGEngine] = None,
    api_key: Optional[str] = None,
    cors_origins: Optional[List[str]] = None,
    jwt_secret: Optional[str] = None,
) -> FastAPI:
    engine_lock = threading.Lock()
    ops_lock = threading.RLock()
    state: Dict[str, Optional[BudgetRAGEngine]] = {"engine": engine}

    def get_engine() -> BudgetRAGEngine:
        current = state["engine"]
        if current is not None:
            return current
        with engine_lock:
            if state["engine"] is None:
                state["engine"] = _build_default_engine()
            return state["engine"]

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        get_engine()
        yield

    expected_api_key = api_key if api_key is not None else os.getenv("PFM_RAG_API_KEY", "").strip()
    resolved_jwt_secret = (
        jwt_secret
        if jwt_secret is not None
        else (os.getenv("PFM_RAG_JWT_SECRET") or os.getenv("JWT_SECRET") or "").strip()
    )
    resolved_jwt_alg = (os.getenv("PFM_RAG_JWT_ALGORITHM") or os.getenv("JWT_ALGORITHM") or "HS256").strip()
    require_jwt_only = (os.getenv("PFM_RAG_AUTH_MODE") or "").strip().lower() == "jwt"
    allowed_origins = _parse_cors_origins(cors_origins)
    allow_credentials = "*" not in allowed_origins

    application = FastAPI(
        title="BudgetBot PFM RAG API",
        description="Conversational Personal Expense Intelligence with Verified Evidence Citations",
        version="1.0.0",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=allow_credentials,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    def _decode_jwt_sub(token: str) -> str:
        if not resolved_jwt_secret:
            raise HTTPException(status_code=401, detail="Invalid or missing credentials.")
        try:
            import jwt as pyjwt

            claims = pyjwt.decode(token, resolved_jwt_secret, algorithms=[resolved_jwt_alg])
        except Exception as exc:
            raise HTTPException(status_code=401, detail="Invalid or expired JWT token.") from exc
        sub = str(claims.get("sub") or "").strip()
        if not sub:
            raise HTTPException(status_code=401, detail="JWT token missing subject (sub) claim.")
        return sub

    def verify_api_key(
        x_api_key: Optional[str] = Header(default=None, alias="X-API-Key"),
        authorization: Optional[str] = Header(default=None),
    ) -> Optional[str]:
        """Authenticate caller via per-user JWT (returns bound user_id) or trusted service API key (returns None)."""
        bearer_token: Optional[str] = None
        if authorization and authorization.lower().startswith("bearer "):
            bearer_token = authorization[7:].strip()

        if require_jwt_only:
            if not bearer_token:
                raise HTTPException(status_code=401, detail="Missing Bearer JWT token.")
            return _decode_jwt_sub(bearer_token)

        if not expected_api_key and not resolved_jwt_secret:
            allow_unauth = os.getenv("PFM_RAG_ALLOW_UNAUTHENTICATED", "").strip().lower() in (
                "1",
                "true",
                "yes",
            )
            if allow_unauth:
                return None
            raise HTTPException(
                status_code=503,
                detail=(
                    "PFM_RAG_API_KEY / PFM_RAG_JWT_SECRET is not configured. "
                    "Set PFM_RAG_JWT_SECRET (recommended), PFM_RAG_API_KEY, or "
                    "PFM_RAG_ALLOW_UNAUTHENTICATED=true for local development."
                ),
            )

        # Trusted service-to-service API key (header or Bearer matching expected_api_key)
        candidate_key = x_api_key or bearer_token
        if expected_api_key and candidate_key and hmac.compare_digest(candidate_key, expected_api_key):
            # If caller also provided a distinct Bearer JWT alongside X-API-Key, bind to that JWT subject.
            if x_api_key and bearer_token and not hmac.compare_digest(bearer_token, expected_api_key):
                return _decode_jwt_sub(bearer_token)
            return None

        # Per-user JWT authentication (prevents cross-tenant IDOR)
        if bearer_token and resolved_jwt_secret and bearer_token.count(".") == 2:
            return _decode_jwt_sub(bearer_token)

        raise HTTPException(status_code=401, detail="Invalid or missing API key or JWT token.")

    def _enforce_user_scope(auth_user_id: Optional[str], requested_user_id: str) -> None:
        if auth_user_id is not None and not hmac.compare_digest(auth_user_id, requested_user_id):
            raise HTTPException(
                status_code=403,
                detail="Forbidden: authenticated subject does not match requested user_id.",
            )

    @application.get("/api/health")
    def health_check() -> Dict[str, object]:
        get_engine()
        return {
            "status": "ok",
            "service": "BudgetBot PFM RAG",
            "auth_enabled": bool(expected_api_key or resolved_jwt_secret),
        }

    @application.post(
        "/api/transactions/sync",
        response_model=SyncResponse,
    )
    def sync_transactions(
        payload: SyncRequest,
        auth_user_id: Optional[str] = Depends(verify_api_key),
    ) -> SyncResponse:
        _enforce_user_scope(auth_user_id, payload.user_id)
        rag_engine = get_engine()
        try:
            with ops_lock:
                count = rag_engine.sync_transactions(payload.user_id, payload.transactions)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except ProviderError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        return SyncResponse(
            synced_count=count,
            message=f"Đã đồng bộ và tạo chỉ mục thành công {count} giao dịch vào hệ thống.",
        )

    @application.post(
        "/api/transactions/import-csv",
        response_model=SyncResponse,
    )
    def import_csv(
        payload: CSVImportRequest,
        auth_user_id: Optional[str] = Depends(verify_api_key),
    ) -> SyncResponse:
        _enforce_user_scope(auth_user_id, payload.user_id)
        rag_engine = get_engine()
        transactions = BankCSVImporter.parse_csv(
            payload.csv_content,
            user_id=payload.user_id,
            default_wallet=payload.default_wallet,
        )
        if not transactions:
            raise HTTPException(status_code=400, detail="No valid transactions found in CSV.")
        try:
            with ops_lock:
                count = rag_engine.sync_transactions(payload.user_id, transactions)
        except ProviderError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        return SyncResponse(
            synced_count=count,
            message=f"Đã nhập và tạo chỉ mục thành công {count} giao dịch từ CSV.",
        )

    @application.delete(
        "/api/transactions/{transaction_id}",
    )
    def delete_transaction(
        transaction_id: str,
        user_id: str = Query(..., min_length=1, max_length=128),
        auth_user_id: Optional[str] = Depends(verify_api_key),
    ) -> Dict[str, str]:
        _enforce_user_scope(auth_user_id, user_id)
        rag_engine = get_engine()
        try:
            with ops_lock:
                deleted = rag_engine.delete_transaction(user_id=user_id, transaction_id=transaction_id)
        except ProviderError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="Transaction not found.")
        return {
            "status": "success",
            "message": f"Đã xóa giao dịch {transaction_id} và cập nhật chỉ mục.",
        }

    @application.post(
        "/api/chat",
        response_model=BudgetResponse,
    )
    def chat_with_budget(
        payload: ChatRequest,
        auth_user_id: Optional[str] = Depends(verify_api_key),
    ) -> BudgetResponse:
        _enforce_user_scope(auth_user_id, payload.user_id)
        if not payload.question.strip():
            raise HTTPException(status_code=400, detail="Question cannot be empty.")
        rag_engine = get_engine()
        history = [m.model_dump() for m in payload.history] if payload.history else None
        try:
            return rag_engine.ask(payload.user_id, payload.question, history=history)
        except ProviderError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

    @application.get(
        "/api/anomalies",
        response_model=List[AnomalyReport],
    )
    def get_anomalies(
        user_id: str = Query(..., min_length=1, max_length=128),
        period: Optional[str] = None,
        auth_user_id: Optional[str] = Depends(verify_api_key),
    ) -> List[AnomalyReport]:
        _enforce_user_scope(auth_user_id, user_id)
        rag_engine = get_engine()
        try:
            return rag_engine.detect_anomalies(user_id, period)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.post(
        "/api/category-correction",
    )
    def correct_category(
        payload: CategoryCorrectionRequest,
        auth_user_id: Optional[str] = Depends(verify_api_key),
    ) -> Dict[str, str]:
        _enforce_user_scope(auth_user_id, payload.user_id)
        rag_engine = get_engine()
        try:
            with ops_lock:
                updated = rag_engine.handle_category_correction(
                    user_id=payload.user_id,
                    transaction_id=payload.transaction_id,
                    new_category=payload.new_category,
                    old_category=payload.old_category,
                )
        except ProviderError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        if not updated:
            raise HTTPException(status_code=404, detail="Transaction not found.")

        return {
            "status": "success",
            "message": f"Đã cập nhật danh mục và tái lập chỉ mục thành công cho giao dịch {payload.transaction_id}.",
        }

    return application


app = create_app()
