"""
Post-Generation Faithfulness Verification Gate for BudgetBot.
Implements ADR 0010: Automated numerical auditing and self-correction reflection loop.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Set, Tuple

from pfm_rag.schema import Transaction

# Patterns representing calendar dates / years that should NOT be audited as monetary amounts
_DATE_PATTERNS = [
    r"\b\d{1,2}[\/\-]\d{1,2}[\/\-]\d{4}\b",  # 15/05/2026 or 15-05-2026
    r"\b\d{4}[\/\-]\d{1,2}[\/\-]\d{1,2}\b",  # 2026-05-15
    r"\b\d{1,2}[\/\-]\d{4}\b",               # 05/2026 or 5-2026
    r"\b\d{4}[\/\-]\d{1,2}\b",               # 2026-05
    r"\bnăm\s+\d{4}\b",                      # năm 2026
]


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
    def _extract_numbers(text: str) -> List[float]:
        """
        Extracts monetary amounts and percentages from Vietnamese text while ignoring dates/years.
        Handles formats like '4.250.000', '4,250,000', '4250000', '40.5%', '236k', '4.5tr'.
        """
        found: List[float] = []
        sanitized = FaithfulnessVerifier._strip_dates(text)

        # 1. Currency numbers with dot thousand separators (e.g., 4.250.000, 500.000đ, 4.250.000,5)
        dot_pattern = r"(?<!\d)(\d{1,3}(?:\.\d{3})+(?:,\d+)?)(?!\d)"
        for a in re.findall(dot_pattern, sanitized):
            cleaned = a.replace(".", "").replace(",", ".")
            try:
                found.append(float(cleaned))
            except ValueError:
                pass
        sanitized = re.sub(dot_pattern, " ", sanitized)

        # 2. Currency numbers with comma thousand separators (e.g., 4,250,000, 4,250,000đ)
        comma_pattern = r"(?<!\d)(\d{1,3}(?:,\d{3})+(?:\.\d+)?)(?!\d)"
        for a in re.findall(comma_pattern, sanitized):
            cleaned = a.replace(",", "")
            try:
                found.append(float(cleaned))
            except ValueError:
                pass
        sanitized = re.sub(comma_pattern, " ", sanitized)

        # 3. Shorthand monetary amounts:
        # 3a. Attached shorthand (e.g., '1tr5', '1tr25', '2triệu5', '50k5', '1m5')
        attached_shorthand_pattern = r"(?<!\d)(\d+)(tr|triệu|trieu|k|m)(\d{1,3})\b"
        for int_part, unit, frac_part in re.findall(attached_shorthand_pattern, sanitized, re.IGNORECASE):
            num = float(f"{int_part}.{frac_part}")
            u = unit.lower()
            if u == "k":
                found.append(num * 1000)
            else:
                found.append(num * 1000000)
        sanitized = re.sub(attached_shorthand_pattern, " ", sanitized, flags=re.IGNORECASE)

        # 3b. Half-unit Vietnamese shorthand (e.g., '1 triệu rưỡi', '2tr rưỡi', '50k rưỡi')
        half_shorthand_pattern = r"(?<!\d)(\d+)\s*(tr|triệu|trieu|k|nghìn|nghin|ngàn|ngan)\s+(?:rưỡi|ruoi)\b"
        for int_part, unit in re.findall(half_shorthand_pattern, sanitized, re.IGNORECASE):
            num = float(int_part) + 0.5
            u = unit.lower()
            if u in ("k", "nghìn", "nghin", "ngàn", "ngan"):
                found.append(num * 1000)
            else:
                found.append(num * 1000000)
        sanitized = re.sub(half_shorthand_pattern, " ", sanitized, flags=re.IGNORECASE)

        # 3c. Standard number + unit shorthand (e.g., '35k', '850k', '15tr', '4.5tr', '4,5 triệu', '20 ngàn', '1.2M')
        shorthand_pattern = r"(?<!\d)(\d+(?:[\.,]\d+)?)\s*(k|nghìn|nghin|ngàn|ngan|tr|triệu|trieu|m)\b"
        for val, unit in re.findall(shorthand_pattern, sanitized, re.IGNORECASE):
            num = float(val.replace(",", "."))
            u = unit.lower()
            if u in ("k", "nghìn", "nghin", "ngàn", "ngan"):
                found.append(num * 1000)
            elif u in ("tr", "triệu", "trieu", "m"):
                found.append(num * 1000000)
        sanitized = re.sub(shorthand_pattern, " ", sanitized, flags=re.IGNORECASE)

        # 4. Percentages (e.g., 40.5%, 28%, +14.13%)
        pct_pattern = r"(?<![\w.])(\d+(?:[\.,]\d+)?)\s*%"
        for p in re.findall(pct_pattern, sanitized):
            found.append(float(p.replace(",", ".")))
        sanitized = re.sub(pct_pattern, " ", sanitized)

        # 5. Explicit currency-suffixed plain integers (e.g., '2000 VNĐ', '500đ')
        explicit_curr_pattern = r"(?<!\d)(\d+)\s*(?:vnđ|vnd|đồng|đ)\b"
        for amt in re.findall(explicit_curr_pattern, sanitized, re.IGNORECASE):
            found.append(float(amt))
        sanitized = re.sub(explicit_curr_pattern, " ", sanitized, flags=re.IGNORECASE)

        # 5b. Transaction / item counts (catches small-integer hallucinations like '3 giao dịch' vs 47)
        count_pattern = (
            r"(?<!\d)(\d{1,4})\s*(?:giao\s*dịch|giao\s*dich|khoản\s*chi|khoan\s*chi|"
            r"khoản\s*thu|khoan\s*thu|transactions?|txns?)\b"
        )
        for cnt in re.findall(count_pattern, sanitized, re.IGNORECASE):
            found.append(float(cnt))
        sanitized = re.sub(count_pattern, " ", sanitized, flags=re.IGNORECASE)

        # 6. Plain integers (>= 4 digits), excluding bare calendar years (1900-2100)
        for pi in re.findall(r"\b\d{4,}\b", sanitized):
            val = float(pi)
            if 1900 <= val <= 2100:
                continue
            if val not in found:
                found.append(val)

        return found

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
        facts: Set[float] = set()

        def _traverse(obj: Any) -> None:
            if isinstance(obj, bool):
                return
            if isinstance(obj, (int, float)):
                fval = round(float(obj), 2)
                facts.add(fval)
                facts.add(abs(fval))
                facts.add(round(fval, 1))
                facts.add(abs(round(fval, 1)))
                facts.add(float(round(fval)))
                facts.add(float(abs(round(fval))))
            elif isinstance(obj, dict):
                # Include category share percentages if breakdown + total_expense are present
                total_exp = obj.get("total_expense")
                breakdown = obj.get("category_breakdown")
                if isinstance(total_exp, (int, float)) and total_exp > 0 and isinstance(breakdown, dict):
                    for cat_val in breakdown.values():
                        if isinstance(cat_val, (int, float)):
                            pct = round(cat_val / total_exp * 100, 2)
                            facts.add(pct)
                            facts.add(round(pct, 1))
                for v in obj.values():
                    _traverse(v)
            elif isinstance(obj, list):
                for item in obj:
                    _traverse(item)

        _traverse(metrics)

        if evidence_transactions:
            facts.add(float(len(evidence_transactions)))
            ev_sum = round(sum(float(t.amount) for t in evidence_transactions), 2)
            facts.add(ev_sum)
            for t in evidence_transactions:
                facts.add(round(float(t.amount), 2))

        return facts

    @classmethod
    def verify(
        cls,
        draft_answer: str,
        metrics: Dict[str, Any],
        evidence_transactions: List[Transaction],
    ) -> Tuple[bool, float, List[str]]:
        """
        Verifies draft answer numbers against ground-truth facts.
        Returns: (passed: bool, faithfulness_score: float, discrepancies: List[str])
        """
        extracted_numbers = cls._extract_numbers(draft_answer)
        if not extracted_numbers:
            return True, 1.0, []

        known_facts = cls.collect_known_facts(metrics, evidence_transactions)
        verified_count = 0
        discrepancies: List[str] = []

        for num in extracted_numbers:
            # Strict tolerance for small integer counts (< 100) so '41 giao dịch' vs '42' or '3' vs '47' is caught.
            # Strict <= 1.0 VND tolerance for monetary amounts (>= 1000) to prevent silent numerical hallucinations
            # (e.g. 4.290.000 vs 4.250.000). Keep small 1% / >= 0.5 tolerance for percentages/decimals (< 1000).
            is_small_int = abs(num) < 100.0 and float(num).is_integer()
            if is_small_int:
                is_matched = any(abs(num - fact) <= 0.5 for fact in known_facts)
            elif abs(num) >= 1000.0:
                is_matched = any(abs(num - fact) <= 1.0 for fact in known_facts)
            else:
                is_matched = any(abs(num - fact) <= max(0.5, 0.01 * abs(fact)) for fact in known_facts)
            if is_matched:
                verified_count += 1
            else:
                discrepancies.append(
                    f"Con số '{num:,.2f}' trong câu trả lời không xuất hiện trong số liệu đã xác thực."
                )

        faithfulness = verified_count / len(extracted_numbers)
        passed = faithfulness >= 0.85 and len(discrepancies) == 0

        return passed, round(faithfulness, 2), discrepancies
