"""
Post-Generation Faithfulness Verification Gate for BudgetBot.
Implements ADR 0010: Automated numerical auditing and self-correction reflection loop.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Set, Tuple

from pfm_rag.schema import Transaction

# Patterns representing calendar dates / years that should NOT be audited as monetary amounts
_DATE_PATTERNS = [
    r"\b\d{1,2}[\/\-]\d{1,2}[\/\-]\d{4}\b",  # 15/05/2026 or 15-05-2026
    r"\b\d{4}[\/\-]\d{1,2}[\/\-]\d{1,2}\b",  # 2026-05-15
    r"\b\d{1,2}[\/\-]\d{4}\b",               # 05/2026 or 5-2026
    r"\b\d{4}[\/\-]\d{1,2}\b",               # 2026-05
    r"\bnăm\s+\d{4}\b",                      # năm 2026
]

_COUNT_METRIC_KEYS = {
    "transaction_count",
    "expense_transaction_count",
    "income_transaction_count",
    "total_transaction_count",
    "total_matched_transactions",
    "count",
    "weekend_count",
    "weekday_count",
    "weekend_active_days",
    "weekday_active_days",
    "active_days",
    "top_n",
}

_DURATION_METRIC_KEYS = {
    "target_months",
    "recommended_months",
    "months_at_current_pace",
    "months_before",
    "months_after",
    "months_saved",
    "months_analyzed",
    "installments",
    "suggested_installments",
}

_NOISY_METADATA_KEYS = {"rank", "weekday"}


class FaithfulnessVerifier:
    """
    Validates draft LLM responses against verified deterministic metrics and transaction records.
    """

    @staticmethod
    def _strip_dates(text: str) -> str:
        cleaned = text
        for pattern in _DATE_PATTERNS:
            cleaned = re.sub(pattern, " ", cleaned, flags=re.IGNORECASE)
        return cleaned

    @staticmethod
    def _extract_typed_numbers(text: str) -> List[Tuple[str, float]]:
        """
        Extracts typed numerical claims `(kind, value)` from Vietnamese/English text:
        - 'amount': monetary amounts (dot/comma thousands, k/tr/tỷ/m/b shorthand, explicit currency decimals, >=4-digit numbers)
        - 'percent': percentages
        - 'count': transaction/item counts ('18 giao dịch', '5 transactions')
        - 'duration': goal/period durations ('18 tháng', '5 months')
        - 'multiplier': ratio/spike multipliers ('gấp 5 lần', '5.2x')
        """
        found: List[Tuple[str, float]] = []
        sanitized = FaithfulnessVerifier._strip_dates(text)

        # 1. Currency numbers with dot thousand separators (e.g., 4.250.000, 500.000đ, 4.250.000,5)
        dot_pattern = r"(?<!\d)(\d{1,3}(?:\.\d{3})+(?:,\d+)?)(?!\d)"
        for a in re.findall(dot_pattern, sanitized):
            cleaned = a.replace(".", "").replace(",", ".")
            try:
                found.append(("amount", float(cleaned)))
            except ValueError:
                pass
        sanitized = re.sub(dot_pattern, " ", sanitized)

        # 2. Currency numbers with comma thousand separators (e.g., 4,250,000, 4,250,000đ)
        comma_pattern = r"(?<!\d)(\d{1,3}(?:,\d{3})+(?:\.\d+)?)(?!\d)"
        for a in re.findall(comma_pattern, sanitized):
            cleaned = a.replace(",", "")
            try:
                found.append(("amount", float(cleaned)))
            except ValueError:
                pass
        sanitized = re.sub(comma_pattern, " ", sanitized)

        # 3. Shorthand monetary amounts:
        # 3a. Attached shorthand (e.g., '1tr5', '1tr25', '2triệu5', '50k5', '1m5', '1tỷ5', '1b5')
        attached_shorthand_pattern = r"(?<!\d)(\d+)(tỷ|tỉ|ty|b|tr|triệu|trieu|k|m)(\d{1,3})\b"
        for int_part, unit, frac_part in re.findall(attached_shorthand_pattern, sanitized, re.IGNORECASE):
            num = float(f"{int_part}.{frac_part}")
            u = unit.lower()
            if u == "k":
                found.append(("amount", num * 1000))
            elif u in ("tỷ", "tỉ", "ty", "b"):
                found.append(("amount", num * 1_000_000_000))
            else:
                found.append(("amount", num * 1_000_000))
        sanitized = re.sub(attached_shorthand_pattern, " ", sanitized, flags=re.IGNORECASE)

        # 3b. Half-unit Vietnamese shorthand (e.g., '1 triệu rưỡi', '2tr rưỡi', '50k rưỡi', '1 tỷ rưỡi')
        half_shorthand_pattern = r"(?<!\d)(\d+)\s*(tỷ|tỉ|ty|tr|triệu|trieu|k|nghìn|nghin|ngàn|ngan)\s+(?:rưỡi|ruoi)\b"
        for int_part, unit in re.findall(half_shorthand_pattern, sanitized, re.IGNORECASE):
            num = float(int_part) + 0.5
            u = unit.lower()
            if u in ("k", "nghìn", "nghin", "ngàn", "ngan"):
                found.append(("amount", num * 1000))
            elif u in ("tỷ", "tỉ", "ty"):
                found.append(("amount", num * 1_000_000_000))
            else:
                found.append(("amount", num * 1_000_000))
        sanitized = re.sub(half_shorthand_pattern, " ", sanitized, flags=re.IGNORECASE)

        # 3c. Standard number + unit shorthand (e.g., '35k', '850k', '15tr', '4.5tr', '1.5 tỷ', '1.2B')
        shorthand_pattern = r"(?<!\d)(\d+(?:[\.,]\d+)?)\s*(k|nghìn|nghin|ngàn|ngan|tr|triệu|trieu|m|tỷ|tỉ|ty|b)\b"
        for val, unit in re.findall(shorthand_pattern, sanitized, re.IGNORECASE):
            num = float(val.replace(",", "."))
            u = unit.lower()
            if u in ("k", "nghìn", "nghin", "ngàn", "ngan"):
                found.append(("amount", num * 1000))
            elif u in ("tr", "triệu", "trieu", "m"):
                found.append(("amount", num * 1_000_000))
            elif u in ("tỷ", "tỉ", "ty", "b"):
                found.append(("amount", num * 1_000_000_000))
        sanitized = re.sub(shorthand_pattern, " ", sanitized, flags=re.IGNORECASE)

        # 4. Percentages (e.g., 40.5%, 28%, +14.13%)
        pct_pattern = r"(?<![\w.])(\d+(?:[\.,]\d+)?)\s*%"
        for p in re.findall(pct_pattern, sanitized):
            found.append(("percent", float(p.replace(",", "."))))
        sanitized = re.sub(pct_pattern, " ", sanitized)

        # 5. Explicit currency-suffixed numbers including decimals (e.g., '2000 VNĐ', '500đ', '236.11 VNĐ')
        explicit_curr_pattern = r"(?<!\d)(\d+(?:[\.,]\d{1,2})?)\s*(?:vnđ|vnd|đồng|đ)\b"
        for amt in re.findall(explicit_curr_pattern, sanitized, re.IGNORECASE):
            found.append(("amount", float(amt.replace(",", "."))))
        sanitized = re.sub(explicit_curr_pattern, " ", sanitized, flags=re.IGNORECASE)

        # 5b. Transaction / item counts (catches small-integer hallucinations like '3 giao dịch' vs 47)
        count_pattern = (
            r"(?<!\d)(\d{1,4})\s*(?:giao\s*dịch|giao\s*dich|khoản\s*chi|khoan\s*chi|"
            r"khoản\s*thu|khoan\s*thu|transactions?|txns?)\b"
        )
        for cnt in re.findall(count_pattern, sanitized, re.IGNORECASE):
            found.append(("count", float(cnt)))
        sanitized = re.sub(count_pattern, " ", sanitized, flags=re.IGNORECASE)

        # 5b2. Multipliers ('gấp 5 lần', 'gấp 3.2x', '5.2x')
        mult_pattern = r"(?:\bgấp\s+|\bgap\s+)(\d+(?:[\.,]\d+)?)\s*(?:lần|lan|x)\b"
        for mv in re.findall(mult_pattern, sanitized, re.IGNORECASE):
            found.append(("multiplier", float(mv.replace(",", "."))))
        sanitized = re.sub(mult_pattern, " ", sanitized, flags=re.IGNORECASE)

        # 5b3. Goal/plan month durations ('cần 18 tháng', 'rút ngắn 4 tháng', '18 months')
        # Exclude calendar month phrases like 'tháng 5' (keyword BEFORE digit)
        dur_pattern = r"(?<!\d)(\d{1,3})\s*(?:tháng|thang|months?)\b"
        for dv in re.findall(dur_pattern, sanitized, re.IGNORECASE):
            val = float(dv)
            if val > 0:
                found.append(("duration", val))
        sanitized = re.sub(dur_pattern, " ", sanitized, flags=re.IGNORECASE)

        # 5c. Strip opaque bank reference / trace / invoice / meter codes before Step 6
        sanitized = re.sub(
            r"\b(?:ft|trx|ref|pos|bds|evn|gd|stk|trace|napas|id|mã|ma)\s*[:#.-]?\s*\d{4,}\b",
            " ",
            sanitized,
            flags=re.IGNORECASE,
        )
        sanitized = re.sub(r"#\d{4,}\b", " ", sanitized)

        # 6. Plain integers (>= 4 digits), excluding bare calendar years (1900-2100)
        seen_vals = {v for _, v in found}
        for pi in re.findall(r"\b\d{4,}\b", sanitized):
            val = float(pi)
            if 1900 <= val <= 2100:
                continue
            if val not in seen_vals:
                found.append(("amount", val))
                seen_vals.add(val)

        return found

    @staticmethod
    def _extract_numbers(text: str) -> List[float]:
        """Backward-compatible wrapper returning all extracted numeric values."""
        return [val for _, val in FaithfulnessVerifier._extract_typed_numbers(text)]

    @classmethod
    def _collect_typed_facts(
        cls,
        metrics: Dict[str, Any],
        evidence_transactions: List[Transaction],
        context_text: Optional[str] = None,
    ) -> Tuple[Set[float], Set[float], Set[float]]:
        """
        Gathers typed ground-truth sets:
        - `general_facts`: verified monetary figures, percentages, multipliers (excluding noisy rank/weekday indices)
        - `count_facts`: strictly verified transaction/item counts
        - `duration_facts`: strictly verified month/year durations (never colliding with transaction counts)
        """
        general_facts: Set[float] = set()
        count_facts: Set[float] = set()
        duration_facts: Set[float] = {1.0, 12.0}

        def _add_variants(target: Set[float], raw_num: float) -> None:
            fval = round(float(raw_num), 2)
            target.add(fval)
            target.add(abs(fval))
            target.add(round(fval, 1))
            target.add(abs(round(fval, 1)))
            target.add(float(round(fval)))
            target.add(float(abs(round(fval))))

        def _traverse(obj: Any, parent_key: Optional[str] = None) -> None:
            if isinstance(obj, bool):
                return
            if isinstance(obj, (int, float)):
                if parent_key in _NOISY_METADATA_KEYS:
                    return
                if parent_key in _COUNT_METRIC_KEYS:
                    _add_variants(count_facts, float(obj))
                if parent_key in _DURATION_METRIC_KEYS:
                    _add_variants(duration_facts, float(obj))
                _add_variants(general_facts, float(obj))
            elif isinstance(obj, dict):
                if parent_key == "category_counts":
                    for cnt_v in obj.values():
                        if isinstance(cnt_v, (int, float)) and not isinstance(cnt_v, bool):
                            _add_variants(count_facts, float(cnt_v))
                            _add_variants(general_facts, float(cnt_v))
                    return
                total_exp = obj.get("total_expense")
                breakdown = obj.get("category_breakdown")
                if isinstance(total_exp, (int, float)) and total_exp > 0 and isinstance(breakdown, dict):
                    for cat_val in breakdown.values():
                        if isinstance(cat_val, (int, float)):
                            pct = round(cat_val / total_exp * 100, 2)
                            general_facts.add(pct)
                            general_facts.add(round(pct, 1))
                for k, v in obj.items():
                    _traverse(v, parent_key=str(k))
            elif isinstance(obj, list):
                if parent_key in ("top_n_items", "anomalies", "goals", "periods_summary"):
                    count_facts.add(float(len(obj)))
                if parent_key == "periods_summary":
                    duration_facts.add(float(len(obj)))
                for item in obj:
                    _traverse(item, parent_key=parent_key)

        _traverse(metrics)

        if evidence_transactions:
            # Only expose len(evidence) as a transaction count when it isn't a truncated preview slice
            reported_total = max(
                int(metrics.get("total_transaction_count") or 0),
                int(metrics.get("total_matched_transactions") or 0),
                int(metrics.get("transaction_count") or 0),
            )
            if reported_total == 0 or len(evidence_transactions) >= reported_total or metrics.get("top_n"):
                count_facts.add(float(len(evidence_transactions)))
                general_facts.add(float(len(evidence_transactions)))
            exp_ev = [t for t in evidence_transactions if not t.is_income]
            inc_ev = [t for t in evidence_transactions if t.is_income]
            if exp_ev:
                general_facts.add(round(sum(float(t.amount) for t in exp_ev), 2))
            if inc_ev:
                general_facts.add(round(sum(float(t.amount) for t in inc_ev), 2))
            for t in evidence_transactions:
                general_facts.add(round(float(t.amount), 2))

        # Include verified figures explicitly present in the deterministic vector-summary context
        # (e.g. older top_3 / min_tx category highlights from AggregationEngine) to prevent false positives.
        if context_text:
            for kind, val in cls._extract_typed_numbers(context_text):
                if kind == "count":
                    _add_variants(count_facts, val)
                    _add_variants(general_facts, val)
                elif kind == "duration":
                    _add_variants(duration_facts, val)
                    _add_variants(general_facts, val)
                else:
                    _add_variants(general_facts, val)

        # Common calendar/annualization constants used in prose (12 months/year, 1 month)
        general_facts.add(1.0)
        general_facts.add(12.0)

        return general_facts, count_facts, duration_facts

    @classmethod
    def collect_known_facts(
        cls,
        metrics: Dict[str, Any],
        evidence_transactions: List[Transaction],
    ) -> Set[float]:
        """
        Gathers all ground-truth numerical facts from deterministic metrics and transactions,
        including absolute magnitudes of signed deltas and category share percentages.
        """
        general_facts, count_facts, duration_facts = cls._collect_typed_facts(metrics, evidence_transactions)
        return general_facts | count_facts | duration_facts

    @classmethod
    def verify(
        cls,
        draft_answer: str,
        metrics: Dict[str, Any],
        evidence_transactions: List[Transaction],
        context_text: Optional[str] = None,
    ) -> Tuple[bool, float, List[str]]:
        """
        Verifies draft answer numbers against ground-truth facts.
        Returns: (passed: bool, faithfulness_score: float, discrepancies: List[str])
        """
        extracted = cls._extract_typed_numbers(draft_answer)
        if not extracted:
            return True, 1.0, []

        general_facts, count_facts, duration_facts = cls._collect_typed_facts(
            metrics,
            evidence_transactions,
            context_text=context_text,
        )
        verified_count = 0
        discrepancies: List[str] = []

        for kind, num in extracted:
            if kind == "count":
                # Strict matching against verified transaction/item counts ONLY (prevents rank/weekday/preview-slice collisions)
                is_matched = any(abs(num - fact) <= 0.5 for fact in count_facts)
            elif kind == "duration":
                # Strict matching against verified duration/month fields ONLY (prevents transaction_count collisions)
                is_matched = any(abs(num - fact) <= 0.5 for fact in duration_facts)
            elif kind == "multiplier":
                is_matched = any(abs(num - fact) <= max(0.25, 0.02 * abs(fact)) for fact in general_facts)
            elif abs(num) < 100.0 and float(num).is_integer():
                is_matched = any(abs(num - fact) <= 0.5 for fact in general_facts)
            elif abs(num) >= 1000.0:
                is_matched = any(abs(num - fact) <= 1.0 for fact in general_facts)
            else:
                is_matched = any(abs(num - fact) <= max(0.5, 0.01 * abs(fact)) for fact in general_facts)

            if is_matched:
                verified_count += 1
            else:
                discrepancies.append(
                    f"Con số '{num:,.2f}' ({kind}) trong câu trả lời không xuất hiện trong số liệu đã xác thực."
                )

        faithfulness = verified_count / len(extracted)
        passed = len(discrepancies) == 0

        return passed, round(faithfulness, 2), discrepancies
