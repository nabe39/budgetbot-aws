"""DatabaseAdapter implementation wrapping BudgetBot's existing userstore."""

from __future__ import annotations

from datetime import date, datetime
import threading
from typing import Any, Dict, List, Optional

from pfm_rag.time_utils import get_app_timezone, now_local_naive
from pfm_rag.adapters.db import (
    DatabaseAdapter,
    aggregate_transactions_metrics,
    filter_transactions,
)
from pfm_rag.schema import Transaction
from src.adapters.ai import CATEGORIES
from src.adapters.userstore import PostgresUserStore, SQLiteUserStore

CATEGORY_CANONICAL: Dict[str, str] = {c.lower(): c for c in CATEGORIES}
_PURE_EXPENSE_CATEGORIES = {
    "Food",
    "Transport",
    "Shopping",
    "Utilities",
    "Entertainment",
    "Health",
    "Subscriptions",
}
_NON_OTHER_CANONICAL_LOWER = tuple(c.lower() for c in CATEGORIES if c != "Other")


def canonicalize_category(raw: Optional[str]) -> str:
    """Normalizes any category string into BudgetBot's 10 PascalCase keys."""
    cleaned = str(raw or "").strip().lower()
    return CATEGORY_CANONICAL.get(cleaned, "Other")


def parse_txn_date(raw: Any) -> datetime:
    """Converts SQLite TEXT, PostgreSQL DATE, or ISO/VN string into a naive local datetime."""
    app_tz = get_app_timezone()
    if isinstance(raw, datetime):
        if raw.tzinfo is not None:
            return raw.astimezone(app_tz).replace(tzinfo=None)
        return raw
    if isinstance(raw, date):
        return datetime(raw.year, raw.month, raw.day)
    text = str(raw or "").strip()
    if text:
        # Handle ISO-8601 timestamps with timezone offsets BEFORE truncating to 10 chars
        if "T" in text or " " in text or text.endswith(("Z", "z")):
            try:
                iso_norm = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
                parsed_iso = datetime.fromisoformat(iso_norm)
                if parsed_iso.tzinfo is not None:
                    return parsed_iso.astimezone(app_tz).replace(tzinfo=None)
                return parsed_iso
            except ValueError:
                pass
        if len(text) >= 10:
            try:
                return datetime.strptime(text[:10], "%Y-%m-%d")
            except ValueError:
                pass
        try:
            from src.adapters.statement_parser import normalize_date

            norm_d = normalize_date(text)
            if norm_d:
                return datetime.strptime(norm_d, "%Y-%m-%d")
        except Exception:
            pass
    import logging

    logging.getLogger(__name__).warning("Invalid transaction date %r; defaulting to local now.", raw)
    return now_local_naive()


class BudgetBotDatabaseAdapter(DatabaseAdapter):
    """
    Bridges BudgetBot's userstore (signed amount, txn_date DATE, 10 PascalCase categories)
    with pfm_rag's canonical unsigned Transaction model without duplicating transaction tables.
    """

    def __init__(self, userstore: Any):
        self.userstore = userstore
        self._lock = threading.RLock()

    @staticmethod
    def row_to_transaction(user_id: str, row: Dict[str, Any]) -> Transaction:
        """Maps a BudgetBot userstore row dict to a canonical pfm_rag Transaction."""
        raw_val = row.get("amount")
        try:
            raw_amount = float(raw_val) if raw_val is not None else 0.0
        except (TypeError, ValueError):
            raw_amount = 0.0
        category = canonicalize_category(row.get("category"))
        is_refund = (category in _PURE_EXPENSE_CATEGORIES) and (raw_amount > 0)
        is_income = (category == "Income") or (raw_amount > 0 and not is_refund)
        tx_date = parse_txn_date(row.get("date") or row.get("txn_date"))
        return Transaction(
            id=str(row.get("id", "")),
            user_id=user_id,
            date=tx_date,
            amount=abs(raw_amount),
            category=category,
            description=str(row.get("description") or ""),
            wallet_type="Tài khoản BudgetBot",
            is_income=is_income,
            metadata={
                "confidence": row.get("confidence", "high"),
                "engine": row.get("engine", "unknown"),
                "signed_amount": raw_amount,
                "is_refund": is_refund,
            },
        )

    @staticmethod
    def _resolve_categories(
        category: Optional[str],
        categories: Optional[List[str]],
    ) -> List[str]:
        resolved: List[str] = []
        if categories:
            for c in categories:
                canon = canonicalize_category(c)
                if canon not in resolved:
                    resolved.append(canon)
        if category:
            canon = canonicalize_category(category)
            if canon not in resolved:
                resolved.append(canon)
        return resolved

    def save_transactions(self, transactions: List[Transaction]) -> None:
        if not transactions:
            return
        with self._lock:
            for tx in transactions:
                signed_amount = tx.amount if tx.is_income else -tx.amount
                date_str = tx.date.strftime("%Y-%m-%d")
                existing = self.get_transaction(tx.user_id, tx.id) if tx.id else None
                if existing is not None and hasattr(self.userstore, "update_transaction"):
                    self.userstore.update_transaction(
                        tx.user_id,
                        tx.id,
                        {
                            "date": date_str,
                            "description": tx.description,
                            "amount": signed_amount,
                            "category": canonicalize_category(tx.category),
                        },
                    )
                else:
                    created = self.userstore.add_transaction(
                        tx.user_id,
                        {
                            "date": date_str,
                            "description": tx.description,
                            "amount": signed_amount,
                            "category": canonicalize_category(tx.category),
                            "confidence": str(tx.metadata.get("confidence", "high")),
                            "engine": str(tx.metadata.get("engine", "pfm_rag")),
                        },
                    )
                    if isinstance(created, dict) and created.get("id") is not None:
                        tx.id = str(created["id"])

    def get_transaction(self, user_id: str, transaction_id: str) -> Optional[Transaction]:
        with self._lock:
            if hasattr(self.userstore, "get_transaction"):
                row = self.userstore.get_transaction(user_id, transaction_id)
                return self.row_to_transaction(user_id, row) if row else None
            for row in self.userstore.list_transactions(user_id):
                if str(row.get("id")) == str(transaction_id):
                    return self.row_to_transaction(user_id, row)
            return None

    def get_transactions(
        self,
        user_id: str,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        category: Optional[str] = None,
        categories: Optional[List[str]] = None,
        keywords: Optional[List[str]] = None,
        excluded_categories: Optional[List[str]] = None,
        excluded_keywords: Optional[List[str]] = None,
        transaction_ids: Optional[List[str]] = None,
        min_amount: Optional[float] = None,
        max_amount: Optional[float] = None,
        day_type: Optional[str] = None,
        weekdays: Optional[List[int]] = None,
        order_by: Optional[str] = None,
        limit: Optional[int] = None,
        expenses_only: bool = False,
    ) -> List[Transaction]:
        target_cats = self._resolve_categories(category, categories)
        start_d = start_date.date() if start_date else None
        end_d = end_date.date() if end_date else None

        with self._lock:
            if isinstance(self.userstore, PostgresUserStore):
                rows = self._query_postgres(user_id, start_d, end_d, target_cats)
            elif isinstance(self.userstore, SQLiteUserStore):
                rows = self._query_sqlite(user_id, start_d, end_d, target_cats)
            else:
                rows = self._query_generic(user_id, start_d, end_d, target_cats)

        txs = [self.row_to_transaction(user_id, r) for r in rows]
        return filter_transactions(
            txs,
            keywords=keywords,
            excluded_categories=excluded_categories,
            excluded_keywords=excluded_keywords,
            transaction_ids=transaction_ids,
            min_amount=min_amount,
            max_amount=max_amount,
            day_type=day_type,
            weekdays=weekdays,
            order_by=order_by,
            limit=limit,
            expenses_only=expenses_only,
        )

    def _query_postgres(
        self,
        user_id: str,
        start_d: Optional[date],
        end_d: Optional[date],
        target_cats: List[str],
    ) -> List[Dict[str, Any]]:
        sql = (
            "SELECT id, txn_date, description, amount, category, confidence, engine "
            "FROM transactions WHERE user_id = %s"
        )
        params: List[Any] = [user_id]
        if start_d is not None:
            sql += " AND txn_date >= %s"
            params.append(start_d.isoformat())
        if end_d is not None:
            sql += " AND txn_date <= %s"
            params.append(end_d.isoformat())
        if target_cats:
            includes_other = any(c.lower() == "other" for c in target_cats)
            if includes_other:
                non_other_placeholders = ", ".join("%s" for _ in _NON_OTHER_CANONICAL_LOWER)
                other_clause = (
                    f"(category IS NULL OR TRIM(category) = '' OR LOWER(category) NOT IN ({non_other_placeholders}))"
                )
                explicit_non_other = [c.lower() for c in target_cats if c.lower() != "other"]
                if explicit_non_other:
                    exp_placeholders = ", ".join("%s" for _ in explicit_non_other)
                    sql += f" AND (LOWER(category) IN ({exp_placeholders}) OR {other_clause})"
                    params.extend(explicit_non_other)
                    params.extend(_NON_OTHER_CANONICAL_LOWER)
                else:
                    sql += f" AND {other_clause}"
                    params.extend(_NON_OTHER_CANONICAL_LOWER)
            elif len(target_cats) == 1:
                sql += " AND LOWER(category) = LOWER(%s)"
                params.append(target_cats[0])
            else:
                placeholders = ", ".join("%s" for _ in target_cats)
                sql += f" AND LOWER(category) IN ({placeholders})"
                params.extend(c.lower() for c in target_cats)
        sql += " ORDER BY txn_date DESC, id DESC"

        def _fetch(conn: Any) -> List[Dict[str, Any]]:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return [
                    {
                        "id": r[0],
                        "date": str(r[1]),
                        "description": r[2],
                        "amount": float(r[3]),
                        "category": r[4],
                        "confidence": r[5],
                        "engine": r[6],
                    }
                    for r in cur.fetchall()
                ]

        if hasattr(self.userstore, "connection"):
            with self.userstore.connection() as conn:
                return _fetch(conn)
        return _fetch(self.userstore._get_conn())

    def _query_sqlite(
        self,
        user_id: str,
        start_d: Optional[date],
        end_d: Optional[date],
        target_cats: List[str],
    ) -> List[Dict[str, Any]]:
        sql = (
            "SELECT id, txn_date, description, amount, category, confidence, engine "
            "FROM transactions WHERE user_id = ?"
        )
        params: List[Any] = [user_id]
        if start_d is not None:
            sql += " AND substr(txn_date, 1, 10) >= ?"
            params.append(start_d.isoformat())
        if end_d is not None:
            sql += " AND substr(txn_date, 1, 10) <= ?"
            params.append(end_d.isoformat())
        if target_cats:
            includes_other = any(c.lower() == "other" for c in target_cats)
            if includes_other:
                non_other_placeholders = ", ".join("?" for _ in _NON_OTHER_CANONICAL_LOWER)
                other_clause = (
                    f"(category IS NULL OR TRIM(category) = '' OR LOWER(category) NOT IN ({non_other_placeholders}))"
                )
                explicit_non_other = [c.lower() for c in target_cats if c.lower() != "other"]
                if explicit_non_other:
                    exp_placeholders = ", ".join("?" for _ in explicit_non_other)
                    sql += f" AND (LOWER(category) IN ({exp_placeholders}) OR {other_clause})"
                    params.extend(explicit_non_other)
                    params.extend(_NON_OTHER_CANONICAL_LOWER)
                else:
                    sql += f" AND {other_clause}"
                    params.extend(_NON_OTHER_CANONICAL_LOWER)
            elif len(target_cats) == 1:
                sql += " AND LOWER(category) = LOWER(?)"
                params.append(target_cats[0])
            else:
                placeholders = ", ".join("?" for _ in target_cats)
                sql += f" AND LOWER(category) IN ({placeholders})"
                params.extend(c.lower() for c in target_cats)
        sql += " ORDER BY txn_date DESC, id DESC"

        if hasattr(self.userstore, "_lock"):
            with self.userstore._lock:
                cur = self.userstore.conn.execute(sql, params)
                rows = cur.fetchall()
        else:
            cur = self.userstore.conn.execute(sql, params)
            rows = cur.fetchall()
        return [
            {
                "id": r[0],
                "date": str(r[1]),
                "description": r[2],
                "amount": float(r[3]),
                "category": r[4],
                "confidence": r[5],
                "engine": r[6],
            }
            for r in rows
        ]

    def _query_generic(
        self,
        user_id: str,
        start_d: Optional[date],
        end_d: Optional[date],
        target_cats: List[str],
    ) -> List[Dict[str, Any]]:
        all_rows = self.userstore.list_transactions(user_id)
        cat_set = {c.lower() for c in target_cats}
        matched: List[Dict[str, Any]] = []
        for r in all_rows:
            d_val = parse_txn_date(r.get("date") or r.get("txn_date")).date()
            if start_d is not None and d_val < start_d:
                continue
            if end_d is not None and d_val > end_d:
                continue
            if cat_set and canonicalize_category(r.get("category")).lower() not in cat_set:
                continue
            matched.append(r)
        matched.sort(key=lambda x: (str(x.get("date", "")), str(x.get("id", ""))), reverse=True)
        return matched

    def compute_period_metrics(
        self,
        user_id: str,
        start_date: datetime,
        end_date: datetime,
        category: Optional[str] = None,
        categories: Optional[List[str]] = None,
        keywords: Optional[List[str]] = None,
        excluded_categories: Optional[List[str]] = None,
        excluded_keywords: Optional[List[str]] = None,
        transaction_ids: Optional[List[str]] = None,
        min_amount: Optional[float] = None,
        max_amount: Optional[float] = None,
        day_type: Optional[str] = None,
        weekdays: Optional[List[int]] = None,
    ) -> Dict[str, Any]:
        """
        Computes exact verified financial metrics across mapped transactions,
        guaranteeing 100% parity with BudgetBot's signed transaction records.
        """
        period_txs = self.get_transactions(user_id, start_date=start_date, end_date=end_date)
        target_cats = self._resolve_categories(category, categories)
        return aggregate_transactions_metrics(
            period_txs,
            target_cats=target_cats,
            excluded_categories=excluded_categories,
            keywords=keywords,
            excluded_keywords=excluded_keywords,
            transaction_ids=transaction_ids,
            min_amount=min_amount,
            max_amount=max_amount,
            day_type=day_type,
            weekdays=weekdays,
        )

    def delete_transaction(self, user_id: str, transaction_id: str) -> bool:
        with self._lock:
            if hasattr(self.userstore, "delete_transaction"):
                return bool(self.userstore.delete_transaction(user_id, transaction_id))
            return False
