"""
Vietnamese Bank Statement CSV Importer.
Implements ADR 0013: Normalizes exports from Vietcombank, MB Bank, TPBank, or generic CSVs.
"""

from __future__ import annotations

import csv
from datetime import datetime
import io
import re
from typing import List, Optional
import uuid

from pfm_rag.schema import Transaction

# Mapping candidate column names to standard keys
DATE_COLUMNS = ["ngày giao dịch", "ngày", "date", "transaction date", "thời gian", "ngay_gd"]
AMOUNT_COLUMNS = ["số tiền", "số tiền ghi nợ", "amount", "debit", "ghi nợ", "so_tien"]
INCOME_COLUMNS = ["số tiền ghi có", "credit", "ghi có", "thu nhập"]
DESC_COLUMNS = ["nội dung", "nội dung giao dịch", "diễn giải", "description", "details", "noi_dung"]
CAT_COLUMNS = ["danh mục", "category", "loại chi tiêu", "danh_muc"]


class BankCSVImporter:
    """
    Parses and normalizes varied CSV personal bank statements into canonical Transaction objects.
    """

    @staticmethod
    def _parse_date(date_str: str) -> Optional[datetime]:
        date_str = (date_str or "").strip()
        if not date_str:
            return None
        formats = [
            "%d/%m/%Y %H:%M:%S",
            "%d/%m/%Y %H:%M",
            "%d/%m/%Y",
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%d",
            "%d-%m-%Y",
            "%d.%m.%Y",
        ]
        for fmt in formats:
            try:
                return datetime.strptime(date_str, fmt)
            except ValueError:
                continue
        # Handle ISO-8601 strings with timezone suffixes (e.g. '2026-05-15T10:30:00Z' or '+07:00')
        try:
            iso_norm = date_str[:-1] + "+00:00" if date_str.endswith(("Z", "z")) else date_str
            parsed = datetime.fromisoformat(iso_norm)
            if parsed.tzinfo is not None:
                from pfm_rag.time_utils import get_app_timezone

                parsed = parsed.astimezone(get_app_timezone()).replace(tzinfo=None)
            return parsed
        except ValueError:
            return None

    @staticmethod
    def _clean_signed_amount(val_str: str) -> float:
        if not val_str:
            return 0.0
        s = val_str.strip()
        # Normalize Unicode minus / dashes to ASCII hyphen-minus
        s = s.replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
        is_neg = (s.startswith("(") and s.endswith(")")) or bool(re.match(r"^(?:[^\d+-]*?)-\s*\d", s)) or s.endswith("-")
        cleaned = re.sub(r"[^\d,\.]", "", s)
        if not cleaned:
            return 0.0
        if "." in cleaned and "," in cleaned:
            if cleaned.rfind(",") > cleaned.rfind("."):
                # 1.000,50
                cleaned = cleaned.replace(".", "").replace(",", ".")
            else:
                # 1,000.50
                cleaned = cleaned.replace(",", "")
        elif "." in cleaned:
            parts = cleaned.split(".")
            # Treat dot as thousands separator for VND (e.g. '150.000', '1.500.000'),
            # but preserve true decimals starting with '0.' (e.g. '0.500' -> 0.5).
            if len(parts) > 1 and parts[0] != "0" and all(len(p) == 3 for p in parts[1:]):
                cleaned = cleaned.replace(".", "")
        elif "," in cleaned:
            parts = cleaned.split(",")
            if len(parts) > 1 and parts[0] != "0" and all(len(p) == 3 for p in parts[1:]):
                cleaned = cleaned.replace(",", "")
            else:
                cleaned = cleaned.replace(",", ".")

        try:
            val = float(cleaned)
            return -abs(val) if is_neg else val
        except ValueError:
            return 0.0

    @classmethod
    def _clean_amount(cls, val_str: str) -> float:
        return abs(cls._clean_signed_amount(val_str))

    @staticmethod
    def _normalize_header(col: str) -> str:
        """Strip trailing unit annotations like '(VNĐ)' / '(VND)' and normalize spaces."""
        cleaned = re.sub(r"\([^)]*\)", " ", str(col or "").strip().lower())
        return re.sub(r"\s+", " ", cleaned).strip()

    @classmethod
    def parse_csv(
        cls,
        csv_content: str,
        user_id: str,
        default_wallet: str = "Tài khoản ngân hàng",
        default_category: str = "Other",
    ) -> List[Transaction]:
        # Strip UTF-8 BOM commonly present in Vietnamese bank / Excel CSV exports
        normalized_csv = csv_content.lstrip("\ufeff")
        reader = csv.DictReader(io.StringIO(normalized_csv))
        if not reader.fieldnames:
            return []

        field_map = {}
        for col in reader.fieldnames:
            if not col:
                continue
            col_lower = cls._normalize_header(col)
            if col_lower in DATE_COLUMNS and "date" not in field_map:
                field_map["date"] = col
            elif col_lower in AMOUNT_COLUMNS and "amount" not in field_map:
                field_map["amount"] = col
            elif col_lower in INCOME_COLUMNS and "income" not in field_map:
                field_map["income"] = col
            elif col_lower in DESC_COLUMNS and "desc" not in field_map:
                field_map["desc"] = col
            elif col_lower in CAT_COLUMNS and "cat" not in field_map:
                field_map["cat"] = col

        transactions: List[Transaction] = []
        for row in reader:
            raw_date = (row.get(field_map.get("date", "")) or "").strip()
            date_val = cls._parse_date(raw_date)
            if date_val is None:
                continue
            desc = (row.get(field_map.get("desc", "")) or "").strip()
            cat = (row.get(field_map.get("cat", "")) or default_category).strip() or default_category

            has_separate_income_col = "income" in field_map
            if has_separate_income_col:
                exp_amt = cls._clean_amount(row.get(field_map.get("amount", "")) or "")
                inc_amt = cls._clean_amount(row.get(field_map.get("income", "")) or "")

                if exp_amt == 0 and inc_amt == 0:
                    continue
                if exp_amt > 0:
                    transactions.append(
                        Transaction(
                            id=f"tx_{uuid.uuid4().hex[:12]}",
                            user_id=user_id,
                            date=date_val,
                            amount=exp_amt,
                            category=cat,
                            description=desc,
                            wallet_type=default_wallet,
                            is_income=False,
                        )
                    )
                if inc_amt > 0:
                    transactions.append(
                        Transaction(
                            id=f"tx_{uuid.uuid4().hex[:12]}",
                            user_id=user_id,
                            date=date_val,
                            amount=inc_amt,
                            category=cat,
                            description=desc,
                            wallet_type=default_wallet,
                            is_income=True,
                        )
                    )
                continue

            signed_amt = cls._clean_signed_amount(row.get(field_map.get("amount", "")) or "")
            if signed_amt == 0:
                continue
            is_income = signed_amt > 0
            amount = abs(signed_amt)

            tx = Transaction(
                id=f"tx_{uuid.uuid4().hex[:12]}",
                user_id=user_id,
                date=date_val,
                amount=amount,
                category=cat,
                description=desc,
                wallet_type=default_wallet,
                is_income=is_income,
            )
            transactions.append(tx)

        return transactions
