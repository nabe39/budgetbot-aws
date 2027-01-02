"""Hybrid LLM Structured Query Planner (Natural Language -> JSON QueryPlan -> NormalizedQuery).

Translates arbitrary Vietnamese/English conversational finance questions (negations, exclusions,
custom date ranges, multi-condition filters, weekdays, sorting, grouping, multi-turn follow-ups)
into a validated Pydantic `LLMQueryPlan` that executes deterministically via parameterized SQL.
Falls back silently to the rule-based `VietnameseNormalizer` when offline, mocked, or on error.
"""

from __future__ import annotations

import calendar
from datetime import datetime, timedelta
import logging
import os
import re
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, Field, field_validator

from pfm_rag.adapters.providers import LLMProvider, MockLLMProvider
from pfm_rag.normalizer import (
    BUDGETBOT_CANONICAL_CATEGORIES,
    CANONICAL_CATEGORIES,
    VietnameseNormalizer,
    _shift_months,
    get_month_range,
    get_quarter_range,
    get_year_range,
)
from pfm_rag.schema import NormalizedQuery, TemporalScope

logger = logging.getLogger(__name__)

_VALID_INTENTS = ("metric_lookup", "semantic_search", "comparison", "anomaly_check", "general_advice")
_VALID_TX_TYPES = ("all", "expense", "income")
_VALID_DAY_TYPES = ("weekend", "weekday", "compare")
_VALID_SORT_BY = ("date_desc", "date_asc", "amount_desc", "amount_asc")
_VALID_GROUP_BY = ("category", "month", "day", "weekday", "merchant")
_VALID_ADVISOR = ("goal", "forecast", "leak", "what_if")

_WEEKDAY_NAMES = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def _coerce_str_list(v: Any) -> List[str]:
    if v is None:
        return []
    if isinstance(v, str):
        s = v.strip()
        return [s] if s else []
    if isinstance(v, (list, tuple, set)):
        out: List[str] = []
        for item in v:
            s = str(item or "").strip()
            if s and s not in out:
                out.append(s)
        return out
    return []


def _coerce_optional_float(v: Any) -> Optional[float]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).strip()
    if not s:
        return None
    cleaned = re.sub(r"[^\d.\-]", "", s.replace(",", ""))
    try:
        return float(cleaned)
    except ValueError:
        return None


def _coerce_optional_int(v: Any) -> Optional[int]:
    f = _coerce_optional_float(v)
    if f is None:
        return None
    return int(round(f))


class LLMPeriodSpec(BaseModel):
    start_date: str
    end_date: str
    label: Optional[str] = None

    @field_validator("start_date", "end_date", mode="before")
    @classmethod
    def _clean_date_str(cls, v: Any) -> str:
        return str(v or "").strip()[:10]


class LLMQueryPlan(BaseModel):
    periods: List[LLMPeriodSpec] = Field(default_factory=list)
    intent: Optional[Literal["metric_lookup", "semantic_search", "comparison", "anomaly_check", "general_advice"]] = None
    is_comparative: bool = False
    include_categories: List[str] = Field(default_factory=list)
    exclude_categories: List[str] = Field(default_factory=list)
    include_keywords: List[str] = Field(default_factory=list)
    exclude_keywords: List[str] = Field(default_factory=list)
    transaction_type: Optional[Literal["all", "expense", "income"]] = None
    min_amount: Optional[float] = None
    max_amount: Optional[float] = None
    day_type: Optional[Literal["weekend", "weekday", "compare"]] = None
    weekdays: Optional[List[int]] = None
    sort_by: Optional[Literal["date_desc", "date_asc", "amount_desc", "amount_asc"]] = None
    top_n: Optional[int] = None
    is_list_query: bool = False
    group_by: Optional[Literal["category", "month", "day", "weekday", "merchant"]] = None
    advisor_intent: Optional[Literal["goal", "forecast", "leak", "what_if"]] = None
    what_if_cut_pct: Optional[float] = None
    is_why_query: bool = False
    use_semantic_search: bool = False
    rewritten_query: Optional[str] = None

    @field_validator("periods", mode="before")
    @classmethod
    def _clean_periods(cls, v: Any) -> List[Any]:
        if not v or not isinstance(v, list):
            return []
        out = []
        for item in v:
            if isinstance(item, dict) and item.get("start_date") and item.get("end_date"):
                out.append(item)
        return out

    @field_validator(
        "include_categories",
        "exclude_categories",
        "include_keywords",
        "exclude_keywords",
        mode="before",
    )
    @classmethod
    def _clean_str_lists(cls, v: Any) -> List[str]:
        return _coerce_str_list(v)

    @field_validator("min_amount", "max_amount", "what_if_cut_pct", mode="before")
    @classmethod
    def _clean_floats(cls, v: Any) -> Optional[float]:
        val = _coerce_optional_float(v)
        if val is not None and val < 0:
            return None
        return val

    @field_validator("top_n", mode="before")
    @classmethod
    def _clean_top_n(cls, v: Any) -> Optional[int]:
        val = _coerce_optional_int(v)
        if val is None or val < 1 or val > 100:
            return None
        return val

    @field_validator("weekdays", mode="before")
    @classmethod
    def _clean_weekdays(cls, v: Any) -> Optional[List[int]]:
        if not v or not isinstance(v, (list, tuple, set)):
            return None
        valid: List[int] = []
        for item in v:
            iv = _coerce_optional_int(item)
            if iv is not None and 0 <= iv <= 6 and iv not in valid:
                valid.append(iv)
        return valid or None

    @field_validator("intent", mode="before")
    @classmethod
    def _clean_intent(cls, v: Any) -> Optional[str]:
        s = str(v or "").strip().lower()
        return s if s in _VALID_INTENTS else None

    @field_validator("transaction_type", mode="before")
    @classmethod
    def _clean_tx_type(cls, v: Any) -> Optional[str]:
        s = str(v or "").strip().lower()
        return s if s in _VALID_TX_TYPES else None

    @field_validator("day_type", mode="before")
    @classmethod
    def _clean_day_type(cls, v: Any) -> Optional[str]:
        s = str(v or "").strip().lower()
        return s if s in _VALID_DAY_TYPES else None

    @field_validator("sort_by", mode="before")
    @classmethod
    def _clean_sort_by(cls, v: Any) -> Optional[str]:
        s = str(v or "").strip().lower()
        return s if s in _VALID_SORT_BY else None

    @field_validator("group_by", mode="before")
    @classmethod
    def _clean_group_by(cls, v: Any) -> Optional[str]:
        s = str(v or "").strip().lower()
        return s if s in _VALID_GROUP_BY else None

    @field_validator("advisor_intent", mode="before")
    @classmethod
    def _clean_advisor(cls, v: Any) -> Optional[str]:
        s = str(v or "").strip().lower()
        return s if s in _VALID_ADVISOR else None

    @field_validator(
        "is_comparative",
        "is_list_query",
        "is_why_query",
        "use_semantic_search",
        mode="before",
    )
    @classmethod
    def _clean_bools(cls, v: Any) -> bool:
        if isinstance(v, bool):
            return v
        if isinstance(v, str):
            return v.strip().lower() in ("1", "true", "yes")
        return bool(v)


def _parse_iso_period_to_scope(spec: LLMPeriodSpec) -> Optional[TemporalScope]:
    try:
        s_day = datetime.strptime(spec.start_date, "%Y-%m-%d")
        e_day = datetime.strptime(spec.end_date, "%Y-%m-%d")
    except ValueError:
        return None
    if e_day < s_day:
        s_day, e_day = e_day, s_day

    start_dt = datetime(s_day.year, s_day.month, s_day.day, 0, 0, 0)
    end_dt = datetime(e_day.year, e_day.month, e_day.day, 23, 59, 59, 999999)

    last_dom = calendar.monthrange(e_day.year, e_day.month)[1]
    if s_day.year == e_day.year and s_day.month == e_day.month and s_day.day == 1 and e_day.day == last_dom:
        return TemporalScope(
            start_date=start_dt,
            end_date=end_dt,
            label=f"Tháng {s_day.month:02d}/{s_day.year}",
            period_key=f"{s_day.year}-{s_day.month:02d}",
        )
    if s_day.year == e_day.year and s_day.month == 1 and s_day.day == 1 and e_day.month == 12 and e_day.day == 31:
        return TemporalScope(
            start_date=start_dt,
            end_date=end_dt,
            label=f"Năm {s_day.year}",
            period_key=str(s_day.year),
        )
    if (
        s_day.year == e_day.year
        and s_day.day == 1
        and s_day.month in (1, 4, 7, 10)
        and e_day.month == s_day.month + 2
        and e_day.day == last_dom
    ):
        q_num = (s_day.month - 1) // 3 + 1
        return TemporalScope(
            start_date=start_dt,
            end_date=end_dt,
            label=f"Quý {q_num}/{s_day.year}",
            period_key=f"{s_day.year}-Q{q_num}",
        )
    if s_day.year <= 2000 and e_day.year >= 2099:
        return TemporalScope(
            start_date=start_dt,
            end_date=end_dt,
            label="Toàn bộ thời gian",
            period_key="ALL",
        )
    if s_day.date() == e_day.date():
        return TemporalScope(
            start_date=start_dt,
            end_date=end_dt,
            label=spec.label or s_day.strftime("%d/%m/%Y"),
            period_key=s_day.strftime("%Y-%m-%d"),
        )
    return TemporalScope(
        start_date=start_dt,
        end_date=end_dt,
        label=spec.label or f"{s_day.strftime('%d/%m/%Y')} - {e_day.strftime('%d/%m/%Y')}",
        period_key=f"{spec.start_date}..{spec.end_date}",
    )


def _canonicalize_category_list(
    raw_cats: List[str],
    normalizer: VietnameseNormalizer,
) -> List[str]:
    allowed = (
        BUDGETBOT_CANONICAL_CATEGORIES
        if normalizer.taxonomy == "budgetbot"
        else CANONICAL_CATEGORIES
    )
    allowed_map = {c.lower(): c for c in allowed}
    out: List[str] = []
    for raw in raw_cats:
        key = raw.strip().lower()
        if not key:
            continue
        canon = allowed_map.get(key) or normalizer.category_aliases.get(key)
        if canon and canon not in out:
            out.append(canon)
    return out


class LLMQueryPlanner:
    """
    Uses a live LLM with JSON mode to translate arbitrary natural-language queries
    into structured, deterministic SQL query parameters.
    """

    @staticmethod
    def is_enabled() -> bool:
        raw = (
            os.getenv("PFM_RAG_LLM_QUERY_PLANNER")
            or os.getenv("RAG_LLM_QUERY_PLANNER")
            or "true"
        ).strip().lower()
        return raw not in ("0", "false", "no")

    @classmethod
    def can_plan(cls, llm: Optional[LLMProvider]) -> bool:
        if not cls.is_enabled() or llm is None or isinstance(llm, MockLLMProvider):
            return False
        return callable(getattr(llm, "generate_json", None))

    @staticmethod
    def _build_prompts(
        question: str,
        reference_time: datetime,
        taxonomy: str,
        history: Optional[List[Dict[str, str]]] = None,
    ) -> Tuple[str, str]:
        if taxonomy == "budgetbot":
            cat_guide = (
                "Food (Ăn uống, cơm, phở, cà phê, trà sữa, đồ ăn), "
                "Transport (Di chuyển, xăng, Grab, taxi, gửi xe), "
                "Shopping (Mua sắm, Shopee, Lazada, quần áo, quà tặng), "
                "Utilities (Hóa đơn, điện, nước, internet, tiền nhà/trọ), "
                "Entertainment (Giải trí, xem phim, CGV, game, du lịch, cầu lông), "
                "Health (Y tế, thuốc, bệnh viện, khám bệnh), "
                "Subscriptions (Gói đăng ký định kỳ, Netflix, Spotify, ChatGPT, iCloud), "
                "Income (Thu nhập, lương, thưởng, được cho tiền), "
                "Transfer (Chuyển khoản, trả nợ, tiết kiệm), "
                "Other (Khác)"
            )
        else:
            cat_guide = ", ".join(CANONICAL_CATEGORIES)

        today_str = reference_time.strftime("%Y-%m-%d")
        weekday_name = _WEEKDAY_NAMES[reference_time.weekday()]

        system_prompt = (
            "You are BudgetBot's deterministic SQL Query Planner. "
            "Translate the user's Vietnamese or English personal finance question into a STRICT JSON object "
            "matching the schema below. Do NOT answer the question. Output ONLY valid JSON.\n\n"
            f"Today: {today_str} ({weekday_name}), Current month: {reference_time.strftime('%Y-%m')}.\n"
            f"Allowed canonical category names: {cat_guide}\n\n"
            "JSON SCHEMA:\n"
            "{\n"
            '  "periods": [{"start_date": "YYYY-MM-DD", "end_date": "YYYY-MM-DD", "label": "optional"}],\n'
            '  "intent": "metric_lookup|semantic_search|comparison|anomaly_check|general_advice",\n'
            '  "is_comparative": false,\n'
            '  "include_categories": [],\n'
            '  "exclude_categories": [],\n'
            '  "include_keywords": [],\n'
            '  "exclude_keywords": [],\n'
            '  "transaction_type": "all|expense|income",\n'
            '  "min_amount": null,\n'
            '  "max_amount": null,\n'
            '  "day_type": null,\n'
            '  "weekdays": null,\n'
            '  "sort_by": "date_desc|date_asc|amount_desc|amount_asc",\n'
            '  "top_n": null,\n'
            '  "is_list_query": false,\n'
            '  "group_by": null,\n'
            '  "advisor_intent": null,\n'
            '  "what_if_cut_pct": null,\n'
            '  "is_why_query": false,\n'
            '  "use_semantic_search": false,\n'
            '  "rewritten_query": null\n'
            "}\n\n"
            "STRICT RULES:\n"
            "1. Dates: Always resolve relative dates using Today. E.g. 'tháng 11' -> full month YYYY-11-01 to YYYY-11-30 "
            "(use the current year unless another year is stated). 'tháng này' / 'trong tháng' -> current month. "
            "'năm nay' / '2026' -> 2026-01-01 to 2026-12-31. 'all time' / 'toàn bộ thời gian' -> 2000-01-01 to 2100-12-31. "
            "If no time period is mentioned and history has none, default to the current month.\n"
            "2. Negation / Exclusion: Phrases like 'không nằm trong', 'ko thuộc', 'ngoài', 'trừ', 'ngoại trừ', "
            "'not in', 'excluding', 'except', 'other than' MUST place those categories in `exclude_categories` "
            "(or keywords in `exclude_keywords`), NEVER in `include_categories`!\n"
            "3. `include_keywords` / `exclude_keywords`: Use ONLY for specific brands/items/people (e.g. 'grab', 'shopee', 'minh', 'cà phê'). "
            "Do NOT put generic words like 'giao dịch', 'tháng', 'chi tiêu', 'ăn uống', 'transaction', 'food' in keywords. "
            "IMPORTANT: When the user asks for a union of a sub-item AND its broad category (e.g. 'đi cf và ăn uống'), put 'Food' in `include_categories` and leave `include_keywords` EMPTY so non-coffee meals are not dropped.\n"
            "4. `is_list_query`: Set true whenever the user asks to list, show, display, or count transactions.\n"
            "5. `transaction_type`: Set 'all' when asking for all transactions / total transaction count / excluding an expense category without saying 'expenses only'; "
            "'expense' when specifically asking about spending/expenses; 'income' when asking about income/salary.\n"
            "6. `group_by`: Use 'month' for 'tháng nào chi nhiều nhất?' / 'by month', 'category' for 'danh mục nào...', "
            "'merchant' for 'quán/thương hiệu nào...', 'weekday' for 'những thứ nào trong tuần / hay ăn vào thứ nào / by day of week' (keep `day_type` null so all 7 days Mon-Sun are included!), "
            "'day' for specific calendar dates ('ngày bao nhiêu / ngày nào trong tháng'); otherwise null.\n"
            "7. `weekdays`: Optional list of integers using Python `weekday()` mapping ONLY: "
            "0=Thứ 2 (Monday), 1=Thứ 3 (Tuesday), 2=Thứ 4 (Wednesday), 3=Thứ 5 (Thursday), 4=Thứ 6 (Friday), 5=Thứ 7 (Saturday), 6=Chủ nhật (Sunday). "
            "NEVER map Thứ 2 to 1! Use `day_type` ('weekend'|'weekday'|'compare') only for weekend vs weekday.\n"
            "8. `comparison`: When comparing two or more periods (e.g. tháng 12 vs tháng 11), put all periods in `periods` (newest first) and set `is_comparative=true`, `intent='comparison'`.\n"
            "9. `advisor_intent`: 'goal' for savings goals/timelines, 'what_if' for cutback simulations (with `what_if_cut_pct`), 'leak' for recurring small expenses, 'forecast' for burn-rate/end-of-month projection.\n"
            "10. `use_semantic_search`: Set true ONLY for fuzzy conceptual queries that don't map cleanly to a single category or keyword (e.g. 'cà phê / trà sữa', 'ăn nhậu', 'quà tặng').\n"
            "11. Follow-ups: If the question references prior turns ('còn tháng 12?', 'trừ cà phê ra', 'top 5 trong đó'), carry over relevant filters/periods from history and set `rewritten_query` to a standalone sentence."
        )

        history_block = ""
        if history:
            recent = history[-8:]
            lines = [
                f"- {t.get('role', 'user')}: {t.get('content', '')}"
                for t in recent
                if isinstance(t, dict) and t.get("content")
            ]
            if lines:
                history_block = "RECENT CONVERSATION HISTORY:\n" + "\n".join(lines) + "\n\n"

        user_prompt = f"{history_block}USER QUESTION: {question}\n\nJSON QUERY PLAN:"
        return system_prompt, user_prompt

    @classmethod
    def plan(
        cls,
        question: str,
        base_norm: NormalizedQuery,
        normalizer: VietnameseNormalizer,
        llm: Optional[LLMProvider],
        history: Optional[List[Dict[str, str]]] = None,
    ) -> NormalizedQuery:
        if not cls.can_plan(llm):
            return base_norm

        sys_prompt, usr_prompt = cls._build_prompts(
            question=question,
            reference_time=normalizer.reference_time,
            taxonomy=normalizer.taxonomy,
            history=history,
        )
        try:
            raw_plan = llm.generate_json(usr_prompt, sys_prompt, schema=LLMQueryPlan)  # type: ignore[union-attr]
            parsed = LLMQueryPlan.model_validate(raw_plan)
        except Exception as exc:
            logger.warning("LLMQueryPlanner failed (%s); falling back to rule-based normalizer.", exc)
            return base_norm

        # Parse periods -> TemporalScope list
        scopes: List[TemporalScope] = []
        for spec in parsed.periods:
            sc = _parse_iso_period_to_scope(spec)
            if sc is not None and not any(existing.period_key == sc.period_key for existing in scopes):
                scopes.append(sc)

        merged = base_norm.model_copy(deep=True)
        merged.planner_used = True

        if scopes:
            merged.temporal_scopes = scopes
            merged.has_explicit_temporal_scope = True

        # Categories: exclude wins if a category appears in both
        excl_cats = _canonicalize_category_list(parsed.exclude_categories, normalizer)
        incl_cats = [
            c for c in _canonicalize_category_list(parsed.include_categories, normalizer)
            if c not in excl_cats
        ]
        merged.target_categories = incl_cats
        merged.excluded_categories = excl_cats

        # Keywords (filter out generic non-discriminative noise words)
        generic_noise = {
            "giao dịch", "giao dich", "transaction", "transactions", "expense", "expenses",
            "chi tiêu", "chi tieu", "tháng", "thang", "năm", "nam", "danh mục", "danh muc",
            "category", "tất cả", "tat ca", "all",
        }
        incl_kws = [k.lower() for k in parsed.include_keywords if k.lower() not in generic_noise]
        excl_kws = [k.lower() for k in parsed.exclude_keywords if k.lower() not in generic_noise]

        # Guardrail: when rule-based normalizer detected a broad-category union (e.g. "đi cf và ăn uống"),
        # do NOT allow LLM planner to narrow away non-coffee Food transactions via include_keywords.
        suppressed_broad_union = (
            not base_norm.use_keyword_filter
            and bool(base_norm.search_keywords or base_norm.semantic_concepts)
            and bool(merged.target_categories)
        )
        if suppressed_broad_union:
            merged.search_keywords = []
            merged.semantic_concepts = []
            merged.use_keyword_filter = False
        else:
            merged.search_keywords = incl_kws
            if not parsed.use_semantic_search:
                merged.semantic_concepts = []
            merged.use_keyword_filter = bool(incl_kws) or (
                parsed.use_semantic_search and bool(merged.semantic_concepts)
            )
        merged.excluded_keywords = excl_kws

        # Scalar & behavioral filters
        merged.min_amount = parsed.min_amount
        merged.max_amount = parsed.max_amount
        merged.day_type = parsed.day_type
        # Deterministic guardrail: if the user explicitly named Vietnamese/English weekday(s)
        # (e.g. 'thứ 2'), ALWAYS trust Python's exact 0..6 mapping over LLM integer guesses.
        if base_norm.weekdays:
            merged.weekdays = list(base_norm.weekdays)
            if merged.day_type != "compare":
                merged.day_type = None
        else:
            merged.weekdays = parsed.weekdays
        merged.sort_by = parsed.sort_by
        merged.top_n = parsed.top_n
        if base_norm.group_by == "weekday":
            merged.group_by = "weekday"
            if merged.day_type != "compare":
                merged.day_type = None
        else:
            merged.group_by = parsed.group_by
            if merged.group_by == "weekday" and merged.day_type != "compare":
                merged.day_type = None
        merged.is_list_query = bool(parsed.is_list_query)
        merged.is_why_query = bool(parsed.is_why_query or base_norm.is_why_query)
        merged.advisor_intent = parsed.advisor_intent
        if parsed.what_if_cut_pct is not None:
            merged.what_if_cut_pct = parsed.what_if_cut_pct

        # Transaction type & include_all_types reconciliation
        tx_type = parsed.transaction_type
        if tx_type is None:
            if excl_cats and not incl_cats:
                tx_type = "all"
            elif incl_cats == ["Income"]:
                tx_type = "income"
            elif merged.is_list_query and not incl_cats:
                tx_type = "all"
            else:
                tx_type = "expense"
        elif tx_type == "income" and "Income" not in incl_cats and not excl_cats:
            income_cat = "Income" if normalizer.taxonomy == "budgetbot" else "Thu nhập"
            merged.target_categories = [income_cat]
        elif "Income" in excl_cats and tx_type == "all":
            tx_type = "expense"

        merged.transaction_type = tx_type  # type: ignore[assignment]
        merged.include_all_types = (tx_type == "all")

        # Intent & comparative alignment
        # Weekend-vs-weekday comparison within a single period is NOT a multi-period comparison
        is_single_period_day_type_cmp = (
            merged.day_type == "compare"
            and len(merged.temporal_scopes) == 1
            and len(base_norm.temporal_scopes) < 2
            and not base_norm.is_comparative
        )
        if is_single_period_day_type_cmp:
            merged.is_comparative = False
            merged.intent = "metric_lookup"
        else:
            merged.is_comparative = bool(parsed.is_comparative or len(merged.temporal_scopes) >= 2)
            if parsed.intent:
                merged.intent = parsed.intent
            elif merged.is_comparative:
                merged.intent = "comparison"
            elif merged.advisor_intent:
                merged.intent = "general_advice"
            elif merged.is_list_query or merged.top_n is not None or merged.group_by is not None:
                merged.intent = "metric_lookup"

        if merged.is_comparative and len(merged.temporal_scopes) == 1:
            if len(base_norm.temporal_scopes) >= 2:
                merged.temporal_scopes = list(base_norm.temporal_scopes)
            else:
                sole = merged.temporal_scopes[0]
                pk = str(sole.period_key or "")
                if re.match(r"^\d{4}-\d{2}$", pk):
                    sy, sm = int(pk[:4]), int(pk[5:7])
                    prev_y, prev_m = _shift_months(sy, sm, -1)
                    ps, pe = get_month_range(prev_y, prev_m)
                    merged.temporal_scopes.append(
                        TemporalScope(
                            start_date=ps,
                            end_date=pe,
                            label=f"Tháng {prev_m:02d}/{prev_y}",
                            period_key=f"{prev_y}-{prev_m:02d}",
                        )
                    )
                elif pk.startswith("W-"):
                    from datetime import timedelta as _td

                    merged.temporal_scopes.append(
                        TemporalScope(
                            start_date=sole.start_date - _td(days=7),
                            end_date=sole.end_date - _td(days=7),
                            label="Tuần trước",
                            period_key="W-prev" if pk != "W-prev" else "W-prev2",
                        )
                    )
                elif re.match(r"^(\d{4})-Q([1-4])$", pk):
                    m_q = re.match(r"^(\d{4})-Q([1-4])$", pk)
                    assert m_q is not None
                    qy, qq = int(m_q.group(1)), int(m_q.group(2))
                    pq_y, pq_q = (qy - 1, 4) if qq == 1 else (qy, qq - 1)
                    ps, pe = get_quarter_range(pq_y, pq_q)
                    merged.temporal_scopes.append(
                        TemporalScope(
                            start_date=ps,
                            end_date=pe,
                            label=f"Quý {pq_q}/{pq_y}",
                            period_key=f"{pq_y}-Q{pq_q}",
                        )
                    )
                elif len(pk) == 4 and pk.isdigit():
                    py = int(pk) - 1
                    ps, pe = get_year_range(py)
                    merged.temporal_scopes.append(
                        TemporalScope(
                            start_date=ps,
                            end_date=pe,
                            label=f"Năm {py}",
                            period_key=str(py),
                        )
                    )
                else:
                    ref = normalizer.reference_time
                    prev_y, prev_m = _shift_months(ref.year, ref.month, -1)
                    ps, pe = get_month_range(prev_y, prev_m)
                    merged.temporal_scopes.append(
                        TemporalScope(
                            start_date=ps,
                            end_date=pe,
                            label=f"Tháng {prev_m:02d}/{prev_y}",
                            period_key=f"{prev_y}-{prev_m:02d}",
                        )
                    )

        if parsed.rewritten_query and parsed.rewritten_query.strip():
            merged.rewritten_query = parsed.rewritten_query.strip()

        return merged
