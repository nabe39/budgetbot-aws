"""Optional LLM rescue for low-confidence (< 0.45) Vietnamese transaction categorization.

Follows the exact 10-category taxonomy in docs/CATEGORY_TAXONOMY.md.
Disabled automatically when no PFM_RAG_LLM_* endpoint/key is configured or when
NLP_LLM_LOW_CONF_FALLBACK=false.
"""
from __future__ import annotations

from collections import OrderedDict
import json
import logging
import re
import threading
from typing import Any, Dict, Optional

from src.config import config
from src.nlp.preprocessor import normalize_override_key, preprocess

logger = logging.getLogger(__name__)

CANONICAL_CATEGORIES = (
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
_CATEGORY_MAP = {cat.lower(): cat for cat in CANONICAL_CATEGORIES}
_THINK_BLOCK_RE = re.compile(r"<(?:think|thought)>.*?</(?:think|thought)>", re.DOTALL | re.IGNORECASE)
_UNCLOSED_THINK_RE = re.compile(r"<(?:think|thought)>.*$", re.DOTALL | re.IGNORECASE)

_CACHE_LOCK = threading.Lock()
_CACHE_MAX_SIZE = 512
_RESULT_CACHE: OrderedDict[tuple[str, str], Dict[str, Any]] = OrderedDict()

_SYSTEM_PROMPT = """You are a precise Vietnamese personal finance transaction classifier for BudgetBot.
Classify the transaction into EXACTLY ONE category from this 10-category taxonomy:
- Food: Direct meals, drinks, snacks, cafes, restaurants, fresh groceries/cooking ingredients (vegetables, meat, fish, Bách Hóa Xanh, market).
- Transport: Commuting, Grab/taxi/Xanh SM, bus/train/flight tickets, fuel/gas, parking, vehicle maintenance, tolls.
- Shopping: Retail goods, clothes, shoes, electronics, cosmetics (son/nước hoa/mỹ phẩm), household items, books, AND ALL outgoing gifts/flowers/wedding money/birthday gifts/lucky money given to others (e.g. "tặng hoa", "tặng son", "mừng cưới", "lì xì cho cháu").
- Utilities: Housing rent/room rent, apartment fees, electricity, water, gas, internet, mobile phone bills.
- Entertainment: Cinema, games, concerts, karaoke, travel/hotels, photobooth/photo shoots, gym/sports/billiards/bowling, leisure activities.
- Health: Pharmacy, medicine, hospital, clinic, dental, eye glasses, vaccines, lab tests, health insurance.
- Subscriptions: Recurring digital software/content/cloud/AI subscriptions (Netflix, Spotify, iCloud, ChatGPT, Claude, GitHub, YouTube Premium).
- Income: Incoming money (salary, bonus, freelance, refund, savings interest, dividends, receiving gifts/lucky money, "được tặng", someone repaying debt to user).
- Transfer: Internal wallet/savings transfers, borrowing money (+), lending money (-), user repaying debt (-), generic P2P bank transfers without a clear consumption purpose.
- Other: Bank fees, ATM cash withdrawal, charity, or opaque transaction codes with no semantic meaning.

Respond STRICTLY with raw valid JSON (no markdown fences, no commentary):
{"category": "Shopping", "confidence": 0.90}"""


def clear_llm_fallback_cache() -> None:
    """Clear the in-memory low-confidence LLM fallback cache."""
    with _CACHE_LOCK:
        _RESULT_CACHE.clear()


def _parse_llm_json(raw_text: str) -> Optional[Dict[str, Any]]:
    text = _THINK_BLOCK_RE.sub("", raw_text or "")
    text = _UNCLOSED_THINK_RE.sub("", text).strip()
    if "```" in text:
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.MULTILINE).strip()
    start_idx = text.find("{")
    end_idx = text.rfind("}")
    if start_idx == -1 or end_idx == -1 or end_idx <= start_idx:
        return None
    try:
        parsed = json.loads(text[start_idx : end_idx + 1])
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _sign_bucket(amount: Optional[float]) -> str:
    if amount is None:
        return "none"
    if amount > 0:
        return "pos"
    if amount < 0:
        return "neg"
    return "zero"


def _resolve_candidate_models(explicit_model: Optional[str]) -> list[str]:
    candidates: list[str] = []
    primary = (explicit_model if explicit_model is not None else (getattr(config, "rag_llm_model", "") or "")).strip()
    if primary:
        candidates.append(primary)
    raw_fallbacks = (getattr(config, "rag_llm_fallback_models", "") or "").strip()
    if raw_fallbacks:
        for item in raw_fallbacks.split(","):
            m = item.strip()
            if m and m not in candidates:
                candidates.append(m)
                break
    return candidates


def _invoke_completion(client: Any, model_name: str, user_prompt: str) -> str:
    base_kwargs: Dict[str, Any] = {
        "model": model_name,
        "temperature": 0.0,
        "max_tokens": 80,
        "messages": [
            {"role": "system", "content": _SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
    }
    raw_thinking = (getattr(config, "rag_llm_enable_thinking", "") or "").strip().lower()
    if raw_thinking in ("0", "false", "no"):
        req_kwargs = dict(base_kwargs)
        req_kwargs["extra_body"] = {"chat_template_kwargs": {"enable_thinking": False}}
        try:
            res = client.chat.completions.create(**req_kwargs)
        except Exception as exc:
            msg = str(exc).lower()
            if "extra_body" in msg or "chat_template_kwargs" in msg or "400" in msg or "422" in msg:
                res = client.chat.completions.create(**base_kwargs)
            else:
                raise
    else:
        res = client.chat.completions.create(**base_kwargs)
    return (res.choices[0].message.content or "").strip()


def classify_low_confidence_with_llm(
    description: str,
    amount: Optional[float] = None,
    *,
    client: Optional[Any] = None,
    model: Optional[str] = None,
    timeout: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """Classify a low-confidence transaction description using the configured Text LLM.

    Returns a predictor-compatible dict (`category`, `confidence`, `confidence_level`, `engine`)
    when the LLM produces a confident non-`Other` classification, otherwise `None`.
    """
    raw_desc = str(description or "").strip()
    if not raw_desc:
        return None

    # Skip pure opaque codes / noise-only strings
    if not preprocess(raw_desc).strip():
        return None

    # Guardrails when using default global config client
    base_url = (getattr(config, "rag_llm_base_url", "") or "").strip() or None
    api_key = (getattr(config, "rag_llm_api_key", "") or "").strip()
    provider_cfg = (getattr(config, "rag_llm_provider", "") or "").strip().lower()
    gemini_key = (getattr(config, "gemini_api_key", "") or "").strip()
    using_gemini_compat = False
    if client is None:
        if not getattr(config, "nlp_llm_low_conf_fallback", False):
            return None
        if not base_url and not api_key:
            if gemini_key and provider_cfg in ("", "gemini", "google"):
                base_url = "https://generativelanguage.googleapis.com/v1beta/openai/"
                api_key = gemini_key
                using_gemini_compat = True
            else:
                return None

    amount_num: Optional[float] = None
    if amount is not None:
        try:
            amount_num = float(amount)
        except (ValueError, TypeError):
            amount_num = None

    cache_key = (normalize_override_key(raw_desc) or raw_desc.lower(), _sign_bucket(amount_num))
    if client is None:
        with _CACHE_LOCK:
            cached = _RESULT_CACHE.get(cache_key)
            if cached is not None:
                _RESULT_CACHE.move_to_end(cache_key)
                return dict(cached)

    candidates = _resolve_candidate_models(model)
    if not candidates:
        candidates = ["gemini-2.0-flash"] if using_gemini_compat else ["gpt-4o-mini"]

    resolved_timeout = float(
        timeout if timeout is not None else getattr(config, "nlp_llm_fallback_timeout", 6.0) or 6.0
    )
    active_client = client
    if active_client is None:
        try:
            from openai import OpenAI

            client_kwargs: Dict[str, Any] = {
                "api_key": api_key or "local-no-key",
                "timeout": resolved_timeout,
                "max_retries": 0,
            }
            if base_url:
                client_kwargs["base_url"] = base_url
            active_client = OpenAI(**client_kwargs)
        except Exception as exc:
            logger.warning("NLP LLM fallback client init failed: %s", exc)
            return None

    amount_hint = f"{amount_num:,.0f} VND" if amount_num is not None else "unknown"
    user_prompt = f"Description: {raw_desc}\nAmount: {amount_hint}\nReturn ONLY valid JSON."

    raw_reply: Optional[str] = None
    last_exc: Optional[Exception] = None
    for model_name in candidates:
        try:
            raw_reply = _invoke_completion(active_client, model_name, user_prompt)
            break
        except Exception as exc:
            last_exc = exc
            logger.warning("NLP LLM low-confidence fallback failed (model=%s): %s", model_name, exc)

    if raw_reply is None:
        if last_exc is not None:
            logger.warning("NLP LLM fallback exhausted for '%s': %s", raw_desc, last_exc)
        return None

    parsed = _parse_llm_json(raw_reply)
    if not parsed:
        return None

    raw_cat = parsed.get("category")
    canonical_cat = _CATEGORY_MAP.get(str(raw_cat or "").strip().lower())
    if not canonical_cat or canonical_cat == "Other":
        return None

    try:
        llm_conf = float(parsed.get("confidence"))
    except (TypeError, ValueError):
        return None

    if llm_conf < 0.55:
        return None

    if llm_conf >= 0.85:
        mapped_conf = round(min(llm_conf, 0.85), 4)
        conf_level = "high"
    else:
        mapped_conf = round(min(max(llm_conf, 0.60), 0.69), 4)
        conf_level = "medium"

    result: Dict[str, Any] = {
        "category": canonical_cat,
        "confidence": mapped_conf,
        "confidence_level": conf_level,
        "engine": "llm_fallback",
    }

    if client is None:
        with _CACHE_LOCK:
            _RESULT_CACHE[cache_key] = dict(result)
            _RESULT_CACHE.move_to_end(cache_key)
            while len(_RESULT_CACHE) > _CACHE_MAX_SIZE:
                _RESULT_CACHE.popitem(last=False)

    return result
