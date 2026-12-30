"""Env-driven config for BudgetBot."""
import logging
import os
from dataclasses import dataclass

_DEFAULT_INSECURE_JWT_SECRET = "budgetbot-secure-jwt-secret-key-32bytes-auth-token"
_GEMINI_OPENAI_COMPAT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
logger = logging.getLogger(__name__)

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass


def _env(name: str, default: str = "") -> str:
    return os.getenv(name, default)


def _env_any(names: tuple[str, ...], default: str = "") -> str:
    for name in names:
        if name in os.environ:
            val = os.getenv(name, "")
            if val != "":
                return val
    for name in names:
        if name in os.environ:
            return os.getenv(name, "")
    return default


@dataclass(frozen=True)
class Config:
    ai_backend: str = _env("AI_BACKEND", "nlp_ml")
    nlp_llm_low_conf_fallback: bool = _env("NLP_LLM_LOW_CONF_FALLBACK", "false").strip().lower() in ("1", "true", "yes")
    nlp_llm_fallback_timeout: float = float(_env("NLP_LLM_FALLBACK_TIMEOUT", "6.0") or "6.0")

    storage_backend: str = _env("STORAGE_BACKEND", "local")
    storage_local_dir: str = _env("STORAGE_LOCAL_DIR", "./_data/uploads")

    userstore_backend: str = _env("USERSTORE_BACKEND", "postgres")
    userstore_postgres_url: str = _env(
        "USERSTORE_POSTGRES_URL",
        "postgresql://postgres:postgres@localhost:5432/budgetbot",
    )
    userstore_sqlite_path: str = _env("USERSTORE_SQLITE_PATH", "./_data/transactions.db")

    default_user_id: str = _env("DEFAULT_USER_ID", "test-user-001")
    app_timezone: str = _env("APP_TIMEZONE", "Asia/Ho_Chi_Minh")
    log_level: str = _env("LOG_LEVEL", "INFO")


    # Frontend serving (opt-out so backend can be pure API for split deploys)
    serve_frontend: bool = _env("SERVE_FRONTEND", "true").lower() == "true"
    cors_origins: str = _env("CORS_ORIGINS", "*")
    allow_insecure_x_user_id: bool = _env("ALLOW_INSECURE_X_USER_ID", "false").strip().lower() in ("1", "true", "yes")
    jwt_secret: str = _env("JWT_SECRET", _DEFAULT_INSECURE_JWT_SECRET)
    jwt_algorithm: str = _env("JWT_ALGORITHM", "HS256")
    jwt_exp_minutes: int = int(_env("JWT_EXP_MINUTES", "60"))

    # RAG module (pfm_rag + ChromaDB + LangChain + Unsloth Studio / OpenAI / Gemini / Ollama)
    rag_enabled: bool = _env("RAG_ENABLED", "true").strip().lower() in ("1", "true", "yes")
    rag_chroma_dir: str = _env_any(("RAG_CHROMA_DIR", "PFM_RAG_CHROMA_DIR", "RAG_VECTOR_DIR"), "./_data/chromadb")
    rag_allow_mock: bool = _env_any(("RAG_ALLOW_MOCK", "PFM_RAG_ALLOW_MOCK"), "true").strip().lower() not in ("0", "false", "no")
    rag_llm_provider: str = _env_any(("PFM_RAG_LLM_PROVIDER", "RAG_LLM_PROVIDER"), "")
    rag_llm_base_url: str = _env_any(("PFM_RAG_LLM_BASE_URL", "RAG_LLM_BASE_URL", "OPENAI_BASE_URL"), "")
    rag_llm_api_key: str = _env_any(("PFM_RAG_LLM_API_KEY", "RAG_LLM_API_KEY", "OPENAI_API_KEY"), "")
    rag_llm_model: str = _env_any(("PFM_RAG_LLM_MODEL", "RAG_LLM_MODEL"), "")
    rag_llm_timeout: float = float(_env_any(("PFM_RAG_LLM_TIMEOUT", "RAG_LLM_TIMEOUT"), "120") or "120")
    rag_llm_streaming: bool = _env_any(("PFM_RAG_LLM_STREAMING", "RAG_LLM_STREAMING"), "true").strip().lower() not in ("0", "false", "no")
    rag_llm_max_tokens: str = _env_any(("PFM_RAG_LLM_MAX_TOKENS", "RAG_LLM_MAX_TOKENS"), "")
    rag_llm_enable_thinking: str = _env_any(("PFM_RAG_LLM_ENABLE_THINKING", "RAG_LLM_ENABLE_THINKING"), "")
    rag_llm_max_retries: str = _env_any(("PFM_RAG_LLM_MAX_RETRIES", "RAG_LLM_MAX_RETRIES"), "")
    rag_llm_fallback_models: str = _env_any(("PFM_RAG_LLM_FALLBACK_MODELS", "RAG_LLM_FALLBACK_MODELS"), "")
    rag_llm_error_fallback: bool = _env_any(("PFM_RAG_LLM_ERROR_FALLBACK", "RAG_LLM_ERROR_FALLBACK"), "false").strip().lower() in ("1", "true", "yes")
    gemini_api_key: str = _env_any(("GEMINI_API_KEY", "GOOGLE_API_KEY"), "")
    ollama_base_url: str = _env("OLLAMA_BASE_URL", "")
    rag_embedding_base_url: str = _env_any(("PFM_RAG_EMBEDDING_BASE_URL", "RAG_EMBEDDING_BASE_URL"), "")
    rag_embedding_api_key: str = _env_any(("PFM_RAG_EMBEDDING_API_KEY", "RAG_EMBEDDING_API_KEY", "OPENAI_API_KEY"), "")
    rag_embedding_model: str = _env_any(("PFM_RAG_EMBEDDING_MODEL", "RAG_EMBEDDING_MODEL"), "")
    rag_embedding_provider: str = _env_any(("PFM_RAG_EMBEDDING_PROVIDER", "RAG_EMBEDDING_PROVIDER"), "")
    rag_embedding_device: str = _env_any(("PFM_RAG_EMBEDDING_DEVICE", "RAG_EMBEDDING_DEVICE"), "cpu")
    rag_embedding_timeout: str = _env_any(("PFM_RAG_EMBEDDING_TIMEOUT", "RAG_EMBEDDING_TIMEOUT"), "")
    rag_embedding_batch_size: str = _env_any(("PFM_RAG_EMBEDDING_BATCH_SIZE", "RAG_EMBEDDING_BATCH_SIZE"), "")

    # Vision / Receipt & PDF extraction (OpenAI-compatible VLM: Unsloth Studio / Ollama / OpenAI / Gemini OpenAI-compat)
    vision_llm_base_url: str = (
        _env_any(("VISION_LLM_BASE_URL", "PFM_RAG_LLM_BASE_URL", "RAG_LLM_BASE_URL", "OPENAI_BASE_URL"), "")
        or (
            _GEMINI_OPENAI_COMPAT_BASE_URL
            if (
                not _env_any(("VISION_LLM_API_KEY", "PFM_RAG_LLM_API_KEY", "RAG_LLM_API_KEY", "OPENAI_API_KEY"), "")
                and bool(_env_any(("GEMINI_API_KEY", "GOOGLE_API_KEY"), ""))
            )
            else ""
        )
    )
    vision_llm_api_key: str = _env_any(
        ("VISION_LLM_API_KEY", "PFM_RAG_LLM_API_KEY", "RAG_LLM_API_KEY", "OPENAI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
        "",
    )
    vision_llm_model: str = (
        _env_any(("VISION_LLM_MODEL", "PFM_RAG_LLM_MODEL", "RAG_LLM_MODEL"), "")
        or (
            "gemini-2.0-flash"
            if (
                not _env_any(("VISION_LLM_BASE_URL", "PFM_RAG_LLM_BASE_URL", "RAG_LLM_BASE_URL", "OPENAI_BASE_URL"), "")
                and not _env_any(("VISION_LLM_API_KEY", "PFM_RAG_LLM_API_KEY", "RAG_LLM_API_KEY", "OPENAI_API_KEY"), "")
                and bool(_env_any(("GEMINI_API_KEY", "GOOGLE_API_KEY"), ""))
            )
            else ""
        )
    )
    vision_image_max_dim: int = int(_env("VISION_IMAGE_MAX_DIM", "1600"))
    vision_max_pdf_pages: int = int(_env("VISION_MAX_PDF_PAGES", "8"))
    vision_timeout_seconds: float = float(_env("VISION_TIMEOUT_SECONDS", "120"))
    vision_ocr_fallback: bool = _env("VISION_OCR_FALLBACK", "true").strip().lower() not in ("0", "false", "no")
    upload_max_file_mb: int = int(_env("UPLOAD_MAX_FILE_MB", "10"))

config = Config()

if config.jwt_secret == _DEFAULT_INSECURE_JWT_SECRET or len(config.jwt_secret) < 32:
    _app_env = os.getenv("APP_ENV", os.getenv("ENVIRONMENT", "")).strip().lower()
    if _app_env in ("prod", "production"):
        raise RuntimeError(
            "JWT_SECRET must be a strong random secret (>=32 chars) in production."
        )
    logger.warning(
        "SECURITY WARNING: JWT_SECRET is using an insecure default or is shorter than 32 characters. "
        "Set a strong random JWT_SECRET in your .env before deploying."
    )
