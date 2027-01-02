"""
Model Provider Adapters for LLMs and Embeddings.
Implements ADR 0012: Cloud OpenAI defaults with offline testing support.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import hashlib
import json
import logging
import os
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple, Type

logger = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    """Raised when an upstream LLM or embedding provider call fails."""


def _pick_active_model_id(models_data: Any) -> Optional[str]:
    """Selects the first loaded model ID (for Unsloth Studio /v1/models), falling back to the first entry."""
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


class EmbeddingProvider(ABC):
    @abstractmethod
    def embed_text(self, text: str) -> List[float]:
        pass

    @abstractmethod
    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        pass


class LLMProvider(ABC):
    @abstractmethod
    def generate(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        pass


class OpenAIEmbeddingProvider(EmbeddingProvider):
    """
    OpenAI and OpenAI-compatible (Unsloth Studio, llama-server, Ollama, LM Studio)
    embedding provider. Supports running on a separate host via `PFM_RAG_EMBEDDING_BASE_URL`
    and auto-discovering the active model via `GET /v1/models` when `model` is blank or 'auto'.
    """

    MAX_BATCH_SIZE = 512
    DEFAULT_REMOTE_BATCH_SIZE = 16

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
        batch_size: Optional[int] = None,
    ):
        from openai import OpenAI

        resolved_base_url = (
            base_url
            if base_url is not None
            else (os.getenv("PFM_RAG_EMBEDDING_BASE_URL") or "")
        ).strip()
        self.base_url: Optional[str] = resolved_base_url or None

        resolved_api_key = (
            api_key
            or os.getenv("PFM_RAG_EMBEDDING_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or ""
        ).strip()
        if not resolved_api_key:
            if self.base_url:
                resolved_api_key = "local-no-key"
            else:
                raise ValueError(
                    "OPENAI_API_KEY (or PFM_RAG_EMBEDDING_BASE_URL for local/remote servers) "
                    "is required for OpenAIEmbeddingProvider."
                )
        self.api_key = resolved_api_key

        env_model = (os.getenv("PFM_RAG_EMBEDDING_MODEL") or "").strip()
        if model is not None:
            self.model = model.strip()
        elif env_model:
            self.model = env_model
        elif self.base_url:
            self.model = "auto"
        else:
            self.model = "text-embedding-3-small"

        if timeout is not None:
            resolved_timeout = float(timeout)
        else:
            raw_timeout = (
                os.getenv("PFM_RAG_EMBEDDING_TIMEOUT")
                or os.getenv("RAG_EMBEDDING_TIMEOUT")
                or ""
            ).strip()
            parsed_timeout: Optional[float] = None
            if raw_timeout:
                try:
                    val = float(raw_timeout)
                    if val > 0:
                        parsed_timeout = val
                except ValueError:
                    pass
            resolved_timeout = (
                parsed_timeout
                if parsed_timeout is not None
                else (90.0 if self.base_url else 35.0)
            )
        self.timeout: float = resolved_timeout

        if max_retries is not None:
            resolved_retries = int(max_retries)
        else:
            resolved_retries = 0 if self.base_url else 1
        self.max_retries: int = resolved_retries

        if batch_size is not None:
            resolved_batch_size = int(batch_size)
        else:
            raw_batch = (
                os.getenv("PFM_RAG_EMBEDDING_BATCH_SIZE")
                or os.getenv("RAG_EMBEDDING_BATCH_SIZE")
                or ""
            ).strip()
            parsed_batch: Optional[int] = None
            if raw_batch:
                try:
                    val = int(raw_batch)
                    if val > 0:
                        parsed_batch = val
                except ValueError:
                    pass
            resolved_batch_size = (
                parsed_batch
                if parsed_batch is not None
                else (self.DEFAULT_REMOTE_BATCH_SIZE if self.base_url else self.MAX_BATCH_SIZE)
            )
        self.batch_size: int = max(1, min(resolved_batch_size, self.MAX_BATCH_SIZE))

        client_kwargs = {
            "api_key": self.api_key,
            "timeout": self.timeout,
            "max_retries": self.max_retries,
        }
        if self.base_url:
            client_kwargs["base_url"] = self.base_url
        self.client = OpenAI(**client_kwargs)
        self._cached_model: Optional[Tuple[int, str]] = None

    def _resolve_model(self) -> str:
        if self.model and self.model.lower() != "auto":
            return self.model
        client_id = id(self.client)
        if self._cached_model and self._cached_model[0] == client_id:
            return self._cached_model[1]
        try:
            models_resp = self.client.models.list()
            data = getattr(models_resp, "data", None) or []
            picked = _pick_active_model_id(data)
            if picked:
                self._cached_model = (client_id, picked)
                return picked
        except Exception as exc:
            logger.debug("Could not auto-detect active embedding model from %s/models: %s", self.base_url, exc)
        return "default"

    @property
    def resolved_model_name(self) -> str:
        if self.model and self.model.lower() != "auto":
            return self.model
        if self._cached_model:
            return self._cached_model[1]
        return "auto"

    def embed_text(self, text: str) -> List[float]:
        target_model = self._resolve_model()
        try:
            res = self.client.embeddings.create(input=[text], model=target_model)
            return res.data[0].embedding
        except Exception as exc:
            logger.exception("Embedding request failed (model=%s, base_url=%s)", target_model, self.base_url)
            raise ProviderError(f"Embedding provider failed: {exc}") from exc

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        target_model = self._resolve_model()
        step = max(1, min(self.batch_size, self.MAX_BATCH_SIZE))
        embeddings: List[List[float]] = []
        try:
            for start in range(0, len(texts), step):
                batch = texts[start : start + step]
                res = self.client.embeddings.create(input=batch, model=target_model)
                ordered_data = sorted(
                    enumerate(res.data),
                    key=lambda pair: getattr(pair[1], "index", pair[0]) if getattr(pair[1], "index", None) is not None else pair[0],
                )
                embeddings.extend(item.embedding for _, item in ordered_data)
            return embeddings
        except Exception as exc:
            logger.exception(
                "Batch embedding request failed (model=%s, base_url=%s, batch_size=%s, total_texts=%s)",
                target_model,
                self.base_url,
                step,
                len(texts),
            )
            raise ProviderError(f"Embedding provider failed: {exc}") from exc


class OpenAILLMProvider(LLMProvider):
    """
    OpenAI and OpenAI-compatible local server (Unsloth Studio, llama-server, Ollama, LM Studio)
    LLM provider. When `base_url` is configured and `model` is omitted or 'auto', dynamically
    resolves the currently active model via `GET /v1/models` (falling back to 'default').
    """

    _THINK_BLOCK_RE = re.compile(
        r"<\|?(?:think|thought)\|?>.*?<(?:/\|?|\|/)(?:think|thought)\|?>",
        re.DOTALL | re.IGNORECASE,
    )
    _UNCLOSED_THINK_RE = re.compile(
        r"<\|?(?:think|thought)\|?>.*$",
        re.DOTALL | re.IGNORECASE,
    )

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: float = 120.0,
        max_retries: int = 2,
    ):
        from openai import OpenAI

        resolved_base_url = (
            base_url
            if base_url is not None
            else (os.getenv("PFM_RAG_LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL") or "")
        ).strip()
        self.base_url: Optional[str] = resolved_base_url or None

        resolved_api_key = (
            api_key
            or os.getenv("PFM_RAG_LLM_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or ""
        ).strip()
        if not resolved_api_key:
            if self.base_url:
                resolved_api_key = "local-no-key"
            else:
                raise ValueError(
                    "OPENAI_API_KEY (or PFM_RAG_LLM_BASE_URL for local servers) is required for OpenAILLMProvider."
                )
        self.api_key = resolved_api_key

        env_model = (os.getenv("PFM_RAG_LLM_MODEL") or "").strip()
        if model is not None:
            self.model = model.strip()
        elif env_model:
            self.model = env_model
        elif self.base_url:
            self.model = "auto"
        else:
            self.model = "gpt-4o-mini"

        client_kwargs = {
            "api_key": self.api_key,
            "timeout": timeout,
            "max_retries": max_retries,
        }
        if self.base_url:
            client_kwargs["base_url"] = self.base_url
        self.client = OpenAI(**client_kwargs)

    def _resolve_model(self) -> str:
        if self.model and self.model.lower() != "auto":
            return self.model
        try:
            models_resp = self.client.models.list()
            data = getattr(models_resp, "data", None) or []
            picked = _pick_active_model_id(data)
            if picked:
                return picked
        except Exception as exc:
            logger.debug("Could not auto-detect active model from %s/models: %s", self.base_url, exc)
        return "default"

    @classmethod
    def _clean_output(cls, text: str) -> str:
        cleaned = cls._THINK_BLOCK_RE.sub("", text or "")
        cleaned = cls._UNCLOSED_THINK_RE.sub("", cleaned)
        return cleaned.strip()

    def generate(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        messages = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        target_model = self._resolve_model()
        try:
            res = self.client.chat.completions.create(
                model=target_model,
                messages=messages,
                temperature=0.2,
            )
            raw_text = res.choices[0].message.content or ""
            return self._clean_output(raw_text)
        except Exception as exc:
            logger.exception("LLM chat completion request failed (model=%s, base_url=%s)", target_model, self.base_url)
            raise ProviderError(f"LLM provider failed: {exc}") from exc


class SentenceTransformerEmbeddingProvider(EmbeddingProvider):
    """
    100% offline local embedding provider powered by HuggingFace / SentenceTransformers.
    Implements ADR 0012 (defaulting to Vietnamese bi-encoder for Vietnamese PFM text).
    """

    DEFAULT_MODEL = "bkai-foundation-models/vietnamese-bi-encoder"

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL,
        device: Optional[str] = None,
        normalize_embeddings: bool = True,
        model_instance: Optional[object] = None,
    ):
        self.model_name = model_name
        self.device = device
        self.normalize_embeddings = normalize_embeddings
        if model_instance is not None:
            self._model = model_instance
        else:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise ImportError(
                    "SentenceTransformerEmbeddingProvider requires 'sentence-transformers'. "
                    "Install with: pip install 'pfm-rag[local]'"
                ) from exc
            try:
                kwargs = {"device": device} if device else {}
                self._model = SentenceTransformer(model_name, **kwargs)
            except Exception as exc:
                logger.exception("Failed to load SentenceTransformer model '%s'", model_name)
                raise ProviderError(f"Local embedding model load failed: {exc}") from exc

    def embed_text(self, text: str) -> List[float]:
        return self.embed_batch([text])[0]

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        if not texts:
            return []
        try:
            vectors = self._model.encode(  # type: ignore[attr-defined]
                texts,
                normalize_embeddings=self.normalize_embeddings,
                show_progress_bar=False,
            )
            return [
                vec.tolist() if hasattr(vec, "tolist") else [float(x) for x in vec]
                for vec in vectors
            ]
        except Exception as exc:
            logger.exception("Local SentenceTransformer encoding failed")
            raise ProviderError(f"Local embedding provider failed: {exc}") from exc


class MockEmbeddingProvider(EmbeddingProvider):
    """
    Deterministic pseudo-embedding for zero-network testing and offline development.
    Generates consistent normalized vectors of dim=384.
    """

    def __init__(self, dim: int = 384):
        self.dim = dim

    def _hash_vector(self, text: str) -> List[float]:
        vec = []
        base = hashlib.sha256(text.encode("utf-8")).digest()
        for i in range(self.dim):
            byte_val = base[i % len(base)]
            vec.append((byte_val / 128.0) - 1.0)
        norm = sum(x**2 for x in vec) ** 0.5 or 1.0
        return [x / norm for x in vec]

    def embed_text(self, text: str) -> List[float]:
        return self._hash_vector(text)

    def embed_batch(self, texts: List[str]) -> List[List[float]]:
        return [self._hash_vector(t) for t in texts]


class MockLLMProvider(LLMProvider):
    """
    Offline deterministic generator for unit testing and CI test runs.
    """

    def generate(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        if "so sánh" in prompt.lower() or "thay đổi" in prompt.lower():
            return "Theo số liệu tài chính đối chiếu, chi tiêu tháng này có sự thay đổi rõ rệt so với tháng trước."
        return "Dựa trên dữ liệu tài chính ghi nhận, chi tiêu của bạn được tổng hợp và đối chiếu chính xác."


class LangChainLLMProvider(LLMProvider):
    """
    LangChain-powered LLMProvider supporting:
      1. OpenAI-compatible local/LAN servers (Unsloth Studio, llama-server, LM Studio)
         with automatic active-model discovery via `GET /v1/models` when model='auto' or blank.
      2. OpenAI cloud (`gpt-4o-mini`, etc.).
      3. Google Gemini (`provider='gemini'`, `langchain-google-genai`).
      4. Ollama local (`provider='ollama'`, `langchain-ollama`).
      5. Any injected LangChain Runnable / BaseChatModel instance.
    """

    def __init__(
        self,
        chat_model: Optional[object] = None,
        *,
        provider: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        temperature: float = 0.2,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
        streaming: Optional[bool] = None,
        max_tokens: Optional[int] = None,
        enable_thinking: Optional[bool] = None,
        fallback_models: Optional[List[str]] = None,
        model_resolver: Optional[Callable[[], str]] = None,
    ):
        try:
            from langchain_core.output_parsers import JsonOutputParser, StrOutputParser
            from langchain_core.prompts import ChatPromptTemplate
            from langchain_core.runnables import RunnableLambda
        except ImportError as exc:
            raise ImportError(
                "LangChainLLMProvider requires 'langchain-core'. "
                "Install with: pip install langchain-core"
            ) from exc

        self._ChatPromptTemplate = ChatPromptTemplate
        self._StrOutputParser = StrOutputParser
        self._JsonOutputParser = JsonOutputParser
        self._RunnableLambda = RunnableLambda

        self._lock = threading.RLock()
        self.temperature = temperature
        self._explicit_max_retries: Optional[int] = max_retries
        self.timeout: float = self._resolve_timeout(timeout)
        self.max_retries: int = max_retries if max_retries is not None else 1
        self.use_streaming: bool = self._resolve_streaming(streaming)
        self.max_tokens: Optional[int] = self._resolve_max_tokens(max_tokens)
        self.enable_thinking: Optional[bool] = self._resolve_enable_thinking(enable_thinking)
        self.fallback_models: List[str] = self._resolve_fallback_models(fallback_models)
        self._model_resolver = model_resolver

        self.provider_name: str = "custom"
        self.base_url: Optional[str] = None
        self.api_key: str = ""
        self.model: str = "custom"
        self.active_model: Optional[str] = None
        self._auto_model: bool = False
        self.chat_model: Optional[object] = None
        self._raw_chain_with_system: Optional[object] = None
        self._raw_chain_user_only: Optional[object] = None
        self._chain_with_system: Optional[object] = None
        self._chain_user_only: Optional[object] = None

        if chat_model is not None:
            self.chat_model = chat_model
            self.provider_name = (provider or type(chat_model).__name__).strip()
            self.base_url = (base_url or "").strip() or None
            resolved_model = (
                (model or "").strip()
                or getattr(chat_model, "model_name", None)
                or getattr(chat_model, "model", None)
                or "custom"
            )
            self.model = str(resolved_model)
            self.active_model = self.model
            self._build_chains(chat_model)
            return

        raw_provider = (
            provider if provider is not None else (os.getenv("PFM_RAG_LLM_PROVIDER") or "")
        ).strip().lower()

        if raw_provider in ("gemini", "google"):
            self._configure_gemini(api_key=api_key, model=model)
        elif raw_provider == "ollama":
            self._configure_ollama(model=model, base_url=base_url)
        elif raw_provider in ("", "langchain", "openai", "openai_compatible", "unsloth"):
            self._configure_openai_compatible(api_key=api_key, model=model, base_url=base_url)
        else:
            raise ValueError(
                f"Unsupported LangChain LLM provider '{raw_provider}'. "
                "Expected one of: langchain, openai, openai_compatible, unsloth, gemini, ollama."
            )

    @staticmethod
    def _resolve_timeout(timeout: Optional[float]) -> float:
        if timeout is not None:
            return float(timeout)
        raw = (os.getenv("PFM_RAG_LLM_TIMEOUT") or os.getenv("RAG_LLM_TIMEOUT") or "").strip()
        if raw:
            try:
                val = float(raw)
                if val > 0:
                    return val
            except ValueError:
                pass
        return 120.0

    @staticmethod
    def _resolve_streaming(streaming: Optional[bool]) -> bool:
        if streaming is not None:
            return bool(streaming)
        raw = (os.getenv("PFM_RAG_LLM_STREAMING") or os.getenv("RAG_LLM_STREAMING") or "").strip().lower()
        if raw:
            return raw not in ("0", "false", "no")
        return True

    @staticmethod
    def _resolve_max_tokens(max_tokens: Optional[int]) -> Optional[int]:
        if max_tokens is not None:
            val = int(max_tokens)
            return val if val > 0 else None
        raw = (os.getenv("PFM_RAG_LLM_MAX_TOKENS") or os.getenv("RAG_LLM_MAX_TOKENS") or "").strip()
        if raw:
            try:
                val = int(raw)
                if val > 0:
                    return val
            except ValueError:
                pass
        return None

    @staticmethod
    def _resolve_enable_thinking(enable_thinking: Optional[bool]) -> Optional[bool]:
        if enable_thinking is not None:
            return bool(enable_thinking)
        raw = (
            os.getenv("PFM_RAG_LLM_ENABLE_THINKING")
            or os.getenv("RAG_LLM_ENABLE_THINKING")
            or ""
        ).strip().lower()
        if raw in ("0", "false", "no"):
            return False
        if raw in ("1", "true", "yes"):
            return True
        return None

    @staticmethod
    def _resolve_fallback_models(fallback_models: Optional[List[str]]) -> List[str]:
        if fallback_models is not None:
            return [m.strip() for m in fallback_models if m and m.strip()]
        raw = (
            os.getenv("PFM_RAG_LLM_FALLBACK_MODELS")
            or os.getenv("RAG_LLM_FALLBACK_MODELS")
            or ""
        ).strip()
        if not raw:
            return []
        return [m.strip() for m in raw.split(",") if m.strip()]

    @staticmethod
    def _is_known_cloud_llm_url(base_url: Optional[str]) -> bool:
        if not base_url:
            return False
        low = base_url.lower()
        return any(
            h in low
            for h in (
                "integrate.api.nvidia.com",
                "api.openai.com",
                "openrouter.ai",
                "generativelanguage.googleapis.com",
                "api.groq.com",
                "api.together.xyz",
                "api.deepseek.com",
            )
        )

    @staticmethod
    def _extract_status_code(exc: Exception) -> Optional[int]:
        code = getattr(exc, "status_code", None)
        if isinstance(code, int):
            return code
        resp = getattr(exc, "response", None)
        if resp is not None:
            r_code = getattr(resp, "status_code", None)
            if isinstance(r_code, int):
                return r_code
        msg = str(exc).lower()
        for c in (400, 404, 410, 422, 429, 500, 502, 503, 504):
            if f"error code: {c}" in msg or f"status {c}" in msg or f"http {c}" in msg:
                return c
        return None

    @classmethod
    def _is_model_unavailable_error(cls, exc: Exception) -> bool:
        return cls._extract_status_code(exc) in (404, 410)

    @classmethod
    def _is_transient_error(cls, exc: Exception) -> bool:
        code = cls._extract_status_code(exc)
        if code in (429, 500, 502, 503, 504):
            return True
        name = type(exc).__name__.lower()
        if any(tok in name for tok in ("timeout", "connectionerror", "ratelimit", "internalserver")):
            return True
        msg = str(exc).lower()
        return any(tok in msg for tok in ("timed out", "timeout", "rate limit", "temporarily unavailable", "connection reset"))

    @classmethod
    def from_config(
        cls,
        provider: Optional[str] = None,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
        **kwargs: Any,
    ) -> "LangChainLLMProvider":
        return cls(
            provider=provider,
            api_key=api_key,
            model=model,
            base_url=base_url,
            **kwargs,
        )

    @classmethod
    def from_env(cls, **kwargs: Any) -> "LangChainLLMProvider":
        raw_provider = (os.getenv("PFM_RAG_LLM_PROVIDER") or "").strip().lower()
        if not raw_provider:
            has_openai_or_url = bool(
                (os.getenv("PFM_RAG_LLM_BASE_URL") or "").strip()
                or (os.getenv("OPENAI_BASE_URL") or "").strip()
                or (os.getenv("PFM_RAG_LLM_API_KEY") or "").strip()
                or (os.getenv("OPENAI_API_KEY") or "").strip()
            )
            if not has_openai_or_url:
                if (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip():
                    raw_provider = "gemini"
                elif (os.getenv("OLLAMA_BASE_URL") or "").strip():
                    raw_provider = "ollama"
        return cls(provider=raw_provider or None, **kwargs)

    def _configure_gemini(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
    ) -> None:
        try:
            from langchain_google_genai import ChatGoogleGenerativeAI
        except ImportError as exc:
            raise ImportError(
                "Gemini provider requires 'langchain-google-genai'. "
                "Install with: pip install 'pfm-rag[gemini]'"
            ) from exc

        resolved_key = (
            api_key
            or os.getenv("PFM_RAG_LLM_API_KEY")
            or os.getenv("GEMINI_API_KEY")
            or os.getenv("GOOGLE_API_KEY")
            or ""
        ).strip()
        if not resolved_key:
            raise ValueError(
                "GEMINI_API_KEY, GOOGLE_API_KEY, or PFM_RAG_LLM_API_KEY is required for Gemini provider."
            )

        candidate_model = (
            model if (model is not None and model.strip()) else (os.getenv("PFM_RAG_LLM_MODEL") or "")
        ).strip()
        if not candidate_model or candidate_model.lower() == "auto":
            candidate_model = "gemini-2.0-flash"

        self.provider_name = "gemini"
        self.base_url = None
        self.api_key = resolved_key
        self.model = candidate_model
        self.active_model = candidate_model
        self._auto_model = False

        self.chat_model = self._build_gemini_chat_model(self.model)
        self._build_chains(self.chat_model)

    def _build_gemini_chat_model(self, target_model: str) -> object:
        from langchain_google_genai import ChatGoogleGenerativeAI

        kwargs: Dict[str, Any] = {
            "model": target_model,
            "google_api_key": self.api_key,
            "temperature": self.temperature,
            "timeout": self.timeout,
            "max_retries": self.max_retries,
        }
        if self.max_tokens is not None:
            kwargs["max_output_tokens"] = self.max_tokens
        return ChatGoogleGenerativeAI(**kwargs)

    def _configure_ollama(
        self,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> None:
        try:
            from langchain_ollama import ChatOllama
        except ImportError:
            try:
                from langchain_community.chat_models import ChatOllama  # type: ignore[no-redef]
            except ImportError as exc:
                raise ImportError(
                    "Ollama provider requires 'langchain-ollama' (or 'langchain-community'). "
                    "Install with: pip install 'pfm-rag[ollama]'"
                ) from exc

        resolved_base_url = (
            base_url
            if (base_url is not None and base_url.strip())
            else (os.getenv("PFM_RAG_LLM_BASE_URL") or os.getenv("OLLAMA_BASE_URL") or "")
        ).strip() or "http://localhost:11434"

        candidate_model = (
            model if (model is not None and model.strip()) else (os.getenv("PFM_RAG_LLM_MODEL") or "")
        ).strip()
        if not candidate_model or candidate_model.lower() == "auto":
            candidate_model = "qwen2.5:7b"

        self.provider_name = "ollama"
        self.base_url = resolved_base_url
        self.api_key = ""
        self.model = candidate_model
        self.active_model = candidate_model
        self._auto_model = False

        self.chat_model = ChatOllama(
            model=self.model,
            base_url=self.base_url,
            temperature=self.temperature,
        )
        self._build_chains(self.chat_model)

    def _configure_openai_compatible(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> None:
        try:
            import langchain_openai  # noqa: F401
        except ImportError as exc:
            raise ImportError(
                "LangChain OpenAI-compatible provider requires 'langchain-openai'. "
                "Install with: pip install langchain-openai"
            ) from exc

        resolved_base_url = (
            base_url
            if base_url is not None
            else (os.getenv("PFM_RAG_LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL") or "")
        ).strip()
        self.base_url = resolved_base_url or None

        if self._explicit_max_retries is not None:
            self.max_retries = max(0, int(self._explicit_max_retries))
        else:
            env_retries = (
                os.getenv("PFM_RAG_LLM_MAX_RETRIES") or os.getenv("RAG_LLM_MAX_RETRIES") or ""
            ).strip()
            default_retries = (
                1
                if not self.base_url
                else (2 if self._is_known_cloud_llm_url(self.base_url) else 0)
            )
            if env_retries:
                try:
                    self.max_retries = max(0, int(env_retries))
                except ValueError:
                    self.max_retries = default_retries
            else:
                self.max_retries = default_retries

        resolved_api_key = (
            api_key
            or os.getenv("PFM_RAG_LLM_API_KEY")
            or os.getenv("OPENAI_API_KEY")
            or ""
        ).strip()
        if not resolved_api_key:
            if self.base_url:
                resolved_api_key = "local-no-key"
            else:
                raise ValueError(
                    "OPENAI_API_KEY (or PFM_RAG_LLM_BASE_URL for Unsloth Studio / local servers) "
                    "is required for LangChainLLMProvider."
                )
        self.api_key = resolved_api_key

        env_model = (os.getenv("PFM_RAG_LLM_MODEL") or "").strip()
        if model is not None and model.strip():
            self.model = model.strip()
        elif env_model:
            self.model = env_model
        elif self.base_url:
            self.model = "auto"
        else:
            self.model = "gpt-4o-mini"

        self.provider_name = "openai_compatible" if self.base_url else "openai"
        self._auto_model = self.model.lower() == "auto"
        self.active_model = None if self._auto_model else self.model

        if not self._auto_model:
            self.chat_model = self._build_openai_chat_model(self.model)
            self._build_chains(self.chat_model)

    def _discover_active_model(self) -> str:
        if self._model_resolver is not None:
            try:
                resolved = (self._model_resolver() or "").strip()
                if resolved:
                    return resolved
            except Exception as exc:
                logger.debug("Custom model_resolver failed: %s", exc)
            return "default"

        if not self.base_url:
            return "gpt-4o-mini"

        try:
            import httpx

            headers: Dict[str, str] = {}
            if self.api_key and self.api_key != "local-no-key":
                headers["Authorization"] = f"Bearer {self.api_key}"
            resp = httpx.get(
                f"{self.base_url.rstrip('/')}/models",
                headers=headers,
                timeout=10.0,
            )
            resp.raise_for_status()
            payload = resp.json()
            data = payload.get("data") or []
            picked = _pick_active_model_id(data)
            if picked:
                return picked
        except Exception as exc:
            logger.debug("Could not auto-detect active model from %s/models: %s", self.base_url, exc)
        if self.active_model and self.active_model != "default":
            return self.active_model
        return "default"

    def _build_openai_chat_model(self, target_model: str) -> object:
        from langchain_openai import ChatOpenAI

        kwargs: Dict[str, Any] = {
            "model": target_model,
            "api_key": self.api_key,
            "temperature": self.temperature,
            "timeout": self.timeout,
            # Retries are orchestrated centrally in _invoke_with_resilience to prevent N*N retry storms
            "max_retries": 0,
        }
        if self.max_tokens is not None:
            kwargs["max_tokens"] = self.max_tokens
        if self.base_url:
            kwargs["base_url"] = self.base_url
            if self.enable_thinking is False:
                kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
        return ChatOpenAI(**kwargs)

    def _build_chains(self, chat_model: object) -> None:
        prompt_sys = self._ChatPromptTemplate.from_messages(
            [
                ("system", "{system_prompt}"),
                ("human", "{user_prompt}"),
            ]
        )
        prompt_usr = self._ChatPromptTemplate.from_messages(
            [
                ("human", "{user_prompt}"),
            ]
        )
        clean_runnable = self._RunnableLambda(lambda text: OpenAILLMProvider._clean_output(str(text)))
        parser = self._StrOutputParser()
        self._raw_chain_with_system = prompt_sys | chat_model | parser
        self._raw_chain_user_only = prompt_usr | chat_model | parser
        self._chain_with_system = self._raw_chain_with_system | clean_runnable
        self._chain_user_only = self._raw_chain_user_only | clean_runnable

    def _ensure_model_ready(self) -> None:
        if not self._auto_model:
            return
        import time as _time

        now_mono = _time.monotonic()
        with self._lock:
            cached_ts = getattr(self, "_auto_model_checked_at", 0.0)
            if (
                self._raw_chain_with_system is not None
                and self.active_model
                and (now_mono - cached_ts) < 60.0
            ):
                return
            resolved = self._discover_active_model()
            self._auto_model_checked_at = now_mono
            if self._raw_chain_with_system is None or resolved != self.active_model:
                chat_model = self._build_openai_chat_model(resolved)
                self.chat_model = chat_model
                self.active_model = resolved
                self._build_chains(chat_model)

    def _select_raw_chain(self, prompt: str, system_prompt: Optional[str]) -> Tuple[Any, Dict[str, str]]:
        self._ensure_model_ready()
        if system_prompt:
            return self._raw_chain_with_system, {
                "system_prompt": system_prompt,
                "user_prompt": prompt,
            }
        return self._raw_chain_user_only, {"user_prompt": prompt}

    def _invoke_text(self, raw_chain: Any, payload: Dict[str, str]) -> str:
        if self.use_streaming and hasattr(raw_chain, "stream"):
            parts: List[str] = []
            for chunk in raw_chain.stream(payload):
                if chunk is None:
                    continue
                text_chunk = str(chunk)
                if text_chunk:
                    parts.append(text_chunk)
            full_text = "".join(parts)
        else:
            full_text = str(raw_chain.invoke(payload))
        return OpenAILLMProvider._clean_output(full_text)

    def _parse_json_object(self, cleaned_text: str) -> Dict[str, Any]:
        text = (cleaned_text or "").strip()
        try:
            parsed = self._JsonOutputParser().parse(text)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

        if "```" in text:
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()
        start_idx = text.find("{")
        end_idx = text.rfind("}")
        if start_idx == -1 or end_idx == -1 or end_idx <= start_idx:
            raise ValueError(f"No JSON object found in LLM output: {text[:160]}")
        parsed = json.loads(text[start_idx : end_idx + 1])
        if not isinstance(parsed, dict):
            raise ValueError(f"Expected JSON object, got {type(parsed).__name__}")
        return parsed

    def _switch_to_model(self, new_model: str) -> None:
        import time as _time

        with self._lock:
            if self.provider_name == "gemini":
                self.chat_model = self._build_gemini_chat_model(new_model)
            else:
                self.chat_model = self._build_openai_chat_model(new_model)
            self.active_model = new_model
            # Hold fallback for TTL window without permanently disabling auto-discovery
            if self._auto_model:
                self._auto_model_checked_at = _time.monotonic()
            self._build_chains(self.chat_model)

    def _invoke_with_resilience(
        self,
        prompt: str,
        system_prompt: Optional[str],
        *,
        json_mode: bool = False,
    ) -> str:
        tried_models: set[str] = set()
        use_json_mode = json_mode and self.provider_name in ("openai", "openai_compatible")

        while True:
            raw_chain, payload = self._select_raw_chain(prompt, system_prompt)
            current_model = str(self.active_model or self.model)

            active_chain = raw_chain
            if use_json_mode and self.chat_model is not None and hasattr(self.chat_model, "bind"):
                try:
                    json_chat = self.chat_model.bind(response_format={"type": "json_object"})
                    prompt_tpl = (
                        self._ChatPromptTemplate.from_messages(
                            [("system", "{system_prompt}"), ("human", "{user_prompt}")]
                        )
                        if system_prompt
                        else self._ChatPromptTemplate.from_messages([("human", "{user_prompt}")])
                    )
                    active_chain = prompt_tpl | json_chat | self._StrOutputParser()
                except Exception:
                    use_json_mode = False
                    active_chain = raw_chain

            max_attempts = max(1, int(self.max_retries) + 1)
            restart_without_json_mode = False
            for attempt in range(max_attempts):
                try:
                    return self._invoke_text(active_chain, payload)
                except Exception as exc:
                    # Fallback if upstream endpoint rejects response_format=json_object
                    if use_json_mode and self._extract_status_code(exc) in (400, 422):
                        logger.warning(
                            "Endpoint rejected response_format=json_object (model=%s); retrying without JSON mode.",
                            current_model,
                        )
                        use_json_mode = False
                        restart_without_json_mode = True
                        break

                    # Model retired / missing (HTTP 404/410) -> switch to fallback model
                    if self._is_model_unavailable_error(exc):
                        tried_models.add(current_model)
                        fallback = next(
                            (m for m in self.fallback_models if m and m not in tried_models),
                            None,
                        )
                        if fallback and self.provider_name in ("openai", "openai_compatible", "gemini"):
                            logger.warning(
                                "Model '%s' unavailable (HTTP %s) on %s; failing over to '%s'.",
                                current_model,
                                self._extract_status_code(exc),
                                self.base_url,
                                fallback,
                            )
                            self._switch_to_model(fallback)
                            break
                        code = self._extract_status_code(exc)
                        raise ProviderError(
                            f"Model '{current_model}' is unavailable (HTTP {code}) at {self.base_url or 'OpenAI'}. "
                            f"Check PFM_RAG_LLM_MODEL or query GET {(self.base_url or '').rstrip('/')}/models."
                        ) from exc

                    # Transient error (429/5xx/timeout/network) -> exponential backoff retry
                    if self._is_transient_error(exc) and attempt + 1 < max_attempts:
                        delay = 0.8 * (2 ** attempt)
                        logger.warning(
                            "Transient LLM error (attempt %d/%d, model=%s): %s. Retrying in %.1fs...",
                            attempt + 1,
                            max_attempts,
                            current_model,
                            exc,
                            delay,
                        )
                        time.sleep(delay)
                        continue
                    raise
            if restart_without_json_mode:
                continue

    def generate(self, prompt: str, system_prompt: Optional[str] = None) -> str:
        try:
            return self._invoke_with_resilience(prompt, system_prompt, json_mode=False)
        except ProviderError:
            raise
        except Exception as exc:
            logger.exception(
                "LangChain LLM invocation failed (provider=%s, model=%s, base_url=%s)",
                self.provider_name,
                self.active_model or self.model,
                self.base_url,
            )
            raise ProviderError(f"LangChain LLM provider failed: {exc}") from exc

    def generate_json(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        schema: Optional[Type[Any]] = None,
    ) -> Dict[str, Any]:
        try:
            cleaned_text = self._invoke_with_resilience(prompt, system_prompt, json_mode=True)
            parsed = self._parse_json_object(cleaned_text)
            if schema is not None:
                validated = schema.model_validate(parsed)
                return validated.model_dump()
            return parsed
        except ProviderError:
            raise
        except Exception as exc:
            logger.exception(
                "LangChain structured JSON invocation failed (provider=%s, model=%s, base_url=%s)",
                self.provider_name,
                self.active_model or self.model,
                self.base_url,
            )
            raise ProviderError(f"LangChain structured output failed: {exc}") from exc
