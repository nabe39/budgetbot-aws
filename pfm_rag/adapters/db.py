"""
Transactional Database Adapter for Personal Finance RAG.
Provides deterministic SQL queries and transaction storage.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from contextlib import contextmanager
from datetime import datetime
import json
from pathlib import Path
import re
import sqlite3
import threading
from typing import Any, Dict, Iterator, List, Optional, Sequence

from pfm_rag.normalizer import strip_vietnamese_diacritics
from pfm_rag.schema import Transaction


def _matches_keywords(tx: Transaction, norm_keywords: Sequence[str]) -> bool:
    if not norm_keywords:
        return True
    haystack = strip_vietnamese_diacritics(f"{tx.description or ''} {tx.wallet_type or ''}")
    for kw in norm_keywords:
        if not kw:
            continue
        if len(kw) <= 3:
            if re.search(r"(?:^|\W)" + re.escape(kw) + r"(?:\W|$)", haystack):
                return True
        else:
            if kw in haystack:
                return True
    return False


def filter_transactions(
    transactions: Sequence[Transaction],
    *,
    keywords: Optional[Sequence[str]] = None,
    excluded_categories: Optional[Sequence[str]] = None,
    excluded_keywords: Optional[Sequence[str]] = None,
    transaction_ids: Optional[Sequence[str]] = None,
    min_amount: Optional[float] = None,
    max_amount: Optional[float] = None,
    day_type: Optional[str] = None,
    weekdays: Optional[Sequence[int]] = None,
    transaction_type: Optional[str] = None,
    order_by: Optional[str] = None,
    limit: Optional[int] = None,
    expenses_only: bool = False,
) -> List[Transaction]:
    """
    Deterministic post-query filter & ordering shared across SQLite, PostgreSQL,
    and host UserStore adapters. Guarantees zero numerical hallucination.
    """
    id_set = {str(tid) for tid in transaction_ids} if transaction_ids is not None else None
    norm_keywords = [strip_vietnamese_diacritics(k) for k in (keywords or []) if str(k).strip()]
    excl_cat_set = {str(c).strip().lower() for c in (excluded_categories or []) if str(c).strip()}
    norm_excl_keywords = [strip_vietnamese_diacritics(k) for k in (excluded_keywords or []) if str(k).strip()]
    weekday_set = {int(w) for w in (weekdays or []) if 0 <= int(w) <= 6}
    tx_type = (transaction_type or "").strip().lower()

    filtered: List[Transaction] = []
    for tx in transactions:
        if (expenses_only or tx_type == "expense") and tx.is_income:
            continue
        if tx_type == "income" and not tx.is_income:
            continue
        if excl_cat_set and tx.category.strip().lower() in excl_cat_set:
            continue
        if id_set is not None and str(tx.id) not in id_set:
            continue
        if norm_keywords and not _matches_keywords(tx, norm_keywords):
            continue
        if norm_excl_keywords and _matches_keywords(tx, norm_excl_keywords):
            continue
        if min_amount is not None and tx.amount < float(min_amount):
            continue
        if max_amount is not None and tx.amount > float(max_amount):
            continue
        if day_type == "weekend" and tx.date.weekday() < 5:
            continue
        if day_type == "weekday" and tx.date.weekday() >= 5:
            continue
        if weekday_set and tx.date.weekday() not in weekday_set:
            continue
        filtered.append(tx)

    def _sort_dt(dt: datetime) -> datetime:
        if dt.tzinfo is not None:
            from pfm_rag.time_utils import get_app_timezone

            return dt.astimezone(get_app_timezone()).replace(tzinfo=None)
        return dt

    if order_by == "amount_desc":
        filtered.sort(key=lambda t: (t.amount, _sort_dt(t.date)), reverse=True)
    elif order_by == "amount_asc":
        filtered.sort(key=lambda t: (t.amount, _sort_dt(t.date)))
    elif order_by == "date_asc":
        filtered.sort(key=lambda t: _sort_dt(t.date))
    elif order_by == "date_desc":
        filtered.sort(key=lambda t: _sort_dt(t.date), reverse=True)

    if limit is not None and limit > 0:
        filtered = filtered[: int(limit)]

    return filtered


def aggregate_transactions_metrics(
    period_txs: Sequence[Transaction],
    *,
    target_cats: Optional[Sequence[str]] = None,
    excluded_categories: Optional[Sequence[str]] = None,
    keywords: Optional[Sequence[str]] = None,
    excluded_keywords: Optional[Sequence[str]] = None,
    transaction_ids: Optional[Sequence[str]] = None,
    min_amount: Optional[float] = None,
    max_amount: Optional[float] = None,
    day_type: Optional[str] = None,
    weekdays: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """
    Computes exact SQL-grade metrics over filtered transactions, including category
    and merchant/description breakdowns.
    """
    excl_cat_set = {str(c).strip().lower() for c in (excluded_categories or []) if str(c).strip()}
    all_expenses = [t for t in period_txs if not t.is_income]
    all_incomes = [t for t in period_txs if t.is_income]

    if excl_cat_set:
        all_expenses = [t for t in all_expenses if t.category.strip().lower() not in excl_cat_set]
        all_incomes = [t for t in all_incomes if t.category.strip().lower() not in excl_cat_set]

    if target_cats:
        target_set = {c.lower() for c in target_cats}
        cat_expenses = [t for t in all_expenses if t.category.lower() in target_set]
        cat_incomes = [t for t in all_incomes if t.category.lower() in target_set]
    else:
        cat_expenses = list(all_expenses)
        cat_incomes = list(all_incomes)

    has_extra_filters = (
        transaction_ids is not None
        or any(
            x is not None and x != []
            for x in (keywords, excluded_keywords, min_amount, max_amount, day_type, weekdays)
        )
    )
    if has_extra_filters:
        filtered_expenses = filter_transactions(
            cat_expenses,
            keywords=keywords,
            excluded_keywords=excluded_keywords,
            transaction_ids=transaction_ids,
            min_amount=min_amount,
            max_amount=max_amount,
            day_type=day_type,
            weekdays=weekdays,
        )
        filtered_incomes = filter_transactions(
            cat_incomes,
            keywords=keywords,
            excluded_keywords=excluded_keywords,
            transaction_ids=transaction_ids,
            min_amount=min_amount,
            max_amount=max_amount,
            day_type=day_type,
            weekdays=weekdays,
        )
        breakdown_source = filtered_expenses
    else:
        filtered_expenses = cat_expenses
        filtered_incomes = cat_incomes
        breakdown_source = (
            cat_expenses
            if (target_cats and len(target_cats) > 1) or excl_cat_set
            else all_expenses
        )

    _income_cat_names = {"income", "thu nhập", "thu nhap", "lương", "luong"}
    is_income_targeted = bool(target_cats and any(c.strip().lower() in _income_cat_names for c in target_cats))
    income_scoped = bool(excl_cat_set or has_extra_filters or is_income_targeted)
    total_inc = round(
        sum(t.amount for t in (filtered_incomes if income_scoped else all_incomes)),
        2,
    )

    def _effective_expense_total(tx_list: Sequence[Transaction]) -> float:
        by_c: Dict[str, float] = {}
        for t in tx_list:
            delta = -t.amount if bool((t.metadata or {}).get("is_refund")) else t.amount
            by_c[t.category] = by_c.get(t.category, 0.0) + delta
        return round(sum(max(0.0, v) for v in by_c.values()), 2)

    period_total_exp = _effective_expense_total(all_expenses)
    is_scoped_query = bool(target_cats or excl_cat_set or has_extra_filters)

    non_refund_expenses = [t for t in filtered_expenses if not bool((t.metadata or {}).get("is_refund"))]
    if filtered_expenses:
        total_exp = _effective_expense_total(filtered_expenses)
        count = len(filtered_expenses)
        avg_exp = round(total_exp / count, 2) if count > 0 else 0.0
        if non_refund_expenses:
            max_tx = max(non_refund_expenses, key=lambda t: (t.amount, t.date))
            max_exp = max_tx.amount
            max_exp_desc = max_tx.description or max_tx.category
            min_exp = min(t.amount for t in non_refund_expenses)
        else:
            max_exp = 0.0
            max_exp_desc = ""
            min_exp = 0.0
    else:
        total_exp = 0.0
        count = 0
        avg_exp = 0.0
        max_exp = 0.0
        max_exp_desc = ""
        min_exp = 0.0

    income_count = len(filtered_incomes) if income_scoped else len(all_incomes)
    total_tx_count = count + income_count

    cat_sums: Dict[str, float] = {}
    cat_counts: Dict[str, int] = {}
    for t in breakdown_source:
        delta = -t.amount if bool((t.metadata or {}).get("is_refund")) else t.amount
        cat_sums[t.category] = round(cat_sums.get(t.category, 0.0) + delta, 2)
        cat_counts[t.category] = cat_counts.get(t.category, 0) + 1
    cat_sums = {k: max(0.0, v) for k, v in cat_sums.items() if v > 0}
    sorted_breakdown = dict(sorted(cat_sums.items(), key=lambda item: item[1], reverse=True))

    savings_expense_base = period_total_exp if (target_cats and not has_extra_filters and not is_income_targeted) else total_exp
    net_savings = round(total_inc - savings_expense_base, 2)
    savings_rate = (net_savings / total_inc * 100.0) if total_inc > 0 else 0.0

    return {
        "transaction_count": count,
        "expense_transaction_count": count,
        "income_transaction_count": income_count,
        "total_transaction_count": total_tx_count,
        "total_expense": total_exp,
        "period_total_expense": period_total_exp,
        "is_scoped_query": is_scoped_query,
        "average_expense": avg_exp,
        "max_expense": max_exp,
        "max_expense_description": max_exp_desc,
        "min_expense": min_exp,
        "total_income": total_inc,
        "net_savings": net_savings,
        "savings_rate_pct": round(savings_rate, 2),
        "category_breakdown": sorted_breakdown,
        "category_counts": cat_counts,
    }


class DatabaseAdapter(ABC):
    @abstractmethod
    def save_transactions(self, transactions: List[Transaction]) -> None:
        pass

    @abstractmethod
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
        pass

    def get_transaction(self, user_id: str, transaction_id: str) -> Optional[Transaction]:
        for tx in self.get_transactions(user_id):
            if tx.id == transaction_id:
                return tx
        return None

    @abstractmethod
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
        pass

    @abstractmethod
    def delete_transaction(self, user_id: str, transaction_id: str) -> bool:
        pass


class SQLiteDatabaseAdapter(DatabaseAdapter):
    """
    Thread-safe SQLite transactional store with multi-tenant primary key isolation.
    """

    def __init__(self, db_path: str = ":memory:"):
        self.db_path = db_path
        self._lock = threading.RLock()
        if db_path == ":memory:":
            self._persistent_conn: Optional[sqlite3.Connection] = sqlite3.connect(
                ":memory:", check_same_thread=False
            )
            self._persistent_conn.row_factory = sqlite3.Row
            self._persistent_conn.create_function("LOWER", 1, lambda s: s.lower() if isinstance(s, str) else s)
        else:
            parent = Path(db_path).expanduser().resolve().parent
            parent.mkdir(parents=True, exist_ok=True)
            self._persistent_conn = None
        self._init_db()

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            if self._persistent_conn is not None:
                try:
                    yield self._persistent_conn
                    self._persistent_conn.commit()
                except Exception:
                    self._persistent_conn.rollback()
                    raise
            else:
                conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
                conn.row_factory = sqlite3.Row
                conn.create_function("LOWER", 1, lambda s: s.lower() if isinstance(s, str) else s)
                try:
                    yield conn
                    conn.commit()
                except Exception:
                    conn.rollback()
                    raise
                finally:
                    conn.close()

    def _init_db(self) -> None:
        with self._connection() as conn:
            if self.db_path != ":memory:":
                conn.execute("PRAGMA journal_mode=WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS transactions (
                    id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    date TEXT NOT NULL,
                    amount REAL NOT NULL,
                    category TEXT NOT NULL,
                    description TEXT,
                    wallet_type TEXT,
                    is_income INTEGER NOT NULL,
                    metadata TEXT NOT NULL DEFAULT '{}',
                    PRIMARY KEY (user_id, id)
                )
                """
            )
            # Migrate older databases (single-column PK on id, or missing metadata column)
            table_info = conn.execute("PRAGMA table_info(transactions)").fetchall()
            cols = {row["name"] for row in table_info}
            pk_cols = [row["name"] for row in table_info if row["pk"] > 0]
            if pk_cols == ["id"]:
                has_meta = "metadata" in cols
                meta_select = "COALESCE(metadata, '{}')" if has_meta else "'{}'"
                conn.execute(
                    """
                    CREATE TABLE transactions_v2 (
                        id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        date TEXT NOT NULL,
                        amount REAL NOT NULL,
                        category TEXT NOT NULL,
                        description TEXT,
                        wallet_type TEXT,
                        is_income INTEGER NOT NULL,
                        metadata TEXT NOT NULL DEFAULT '{}',
                        PRIMARY KEY (user_id, id)
                    )
                    """
                )
                conn.execute(
                    f"""
                    INSERT OR REPLACE INTO transactions_v2 (
                        id, user_id, date, amount, category, description, wallet_type, is_income, metadata
                    )
                    SELECT id, user_id, date, amount, category, description, wallet_type, is_income, {meta_select}
                    FROM transactions
                    """
                )
                conn.execute("DROP TABLE transactions")
                conn.execute("ALTER TABLE transactions_v2 RENAME TO transactions")
            elif "metadata" not in cols:
                conn.execute("ALTER TABLE transactions ADD COLUMN metadata TEXT NOT NULL DEFAULT '{}'")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tx_user_date ON transactions(user_id, date)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tx_user_cat ON transactions(user_id, category)")

    @staticmethod
    def _row_to_transaction(row: sqlite3.Row) -> Transaction:
        raw_meta = row["metadata"] if "metadata" in row.keys() and row["metadata"] else "{}"
        try:
            metadata = json.loads(raw_meta)
            if not isinstance(metadata, dict):
                metadata = {}
        except (ValueError, TypeError):
            metadata = {}

        return Transaction(
            id=row["id"],
            user_id=row["user_id"],
            date=datetime.fromisoformat(row["date"]),
            amount=row["amount"],
            category=row["category"],
            description=row["description"] or "",
            wallet_type=row["wallet_type"] or "Tiền mặt",
            is_income=bool(row["is_income"]),
            metadata=metadata,
        )

    @staticmethod
    def _resolve_categories(
        category: Optional[str],
        categories: Optional[List[str]],
    ) -> List[str]:
        resolved: List[str] = []
        if categories:
            for c in categories:
                if c and c not in resolved:
                    resolved.append(c)
        if category and category not in resolved:
            resolved.append(category)
        return resolved

    def save_transactions(self, transactions: List[Transaction]) -> None:
        if not transactions:
            return
        with self._connection() as conn:
            conn.executemany(
                """
                INSERT INTO transactions (
                    id, user_id, date, amount, category, description, wallet_type, is_income, metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, id) DO UPDATE SET
                    date = excluded.date,
                    amount = excluded.amount,
                    category = excluded.category,
                    description = excluded.description,
                    wallet_type = excluded.wallet_type,
                    is_income = excluded.is_income,
                    metadata = excluded.metadata
                """,
                [
                    (
                        t.id,
                        t.user_id,
                        t.date.isoformat(),
                        t.amount,
                        t.category,
                        t.description,
                        t.wallet_type,
                        1 if t.is_income else 0,
                        json.dumps(t.metadata, ensure_ascii=False),
                    )
                    for t in transactions
                ],
            )

    def get_transaction(self, user_id: str, transaction_id: str) -> Optional[Transaction]:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM transactions WHERE user_id = ? AND id = ?",
                (user_id, transaction_id),
            ).fetchone()
            return self._row_to_transaction(row) if row else None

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
        query = "SELECT * FROM transactions WHERE user_id = ?"
        params: List[Any] = [user_id]

        if start_date:
            query += " AND replace(date, ' ', 'T') >= ?"
            params.append(start_date.isoformat())
        if end_date:
            query += " AND replace(date, ' ', 'T') <= ?"
            params.append(end_date.isoformat())

        target_cats = self._resolve_categories(category, categories)
        if len(target_cats) == 1:
            query += " AND LOWER(category) = LOWER(?)"
            params.append(target_cats[0])
        elif len(target_cats) > 1:
            placeholders = ", ".join("?" for _ in target_cats)
            query += f" AND LOWER(category) IN ({placeholders})"
            params.extend(c.lower() for c in target_cats)

        if expenses_only:
            query += " AND is_income = 0"
        if min_amount is not None:
            query += " AND amount >= ?"
            params.append(float(min_amount))
        if max_amount is not None:
            query += " AND amount <= ?"
            params.append(float(max_amount))

        query += " ORDER BY date DESC"

        with self._connection() as conn:
            rows = conn.execute(query, params).fetchall()
            txs = [self._row_to_transaction(row) for row in rows]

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
        Executes verified deterministic SQL aggregations for totals, averages, and breakdowns.
        """
        if transaction_ids is not None or any(
            x is not None and x != []
            for x in (keywords, excluded_categories, excluded_keywords, min_amount, max_amount, day_type, weekdays)
        ):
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

        params: List[Any] = [user_id, start_date.isoformat(), end_date.isoformat()]
        target_cats = self._resolve_categories(category, categories)

        cat_filter = ""
        if len(target_cats) == 1:
            cat_filter = " AND LOWER(category) = LOWER(?)"
            params.append(target_cats[0])
        elif len(target_cats) > 1:
            placeholders = ", ".join("?" for _ in target_cats)
            cat_filter = f" AND LOWER(category) IN ({placeholders})"
            params.extend(c.lower() for c in target_cats)

        _income_cat_names = {"income", "thu nhập", "thu nhap", "lương", "luong"}
        is_income_targeted = bool(target_cats and any(c.strip().lower() in _income_cat_names for c in target_cats))

        with self._connection() as conn:
            exp_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) as count,
                    COALESCE(SUM(amount), 0.0) as total,
                    COALESCE(AVG(amount), 0.0) as avg_amount,
                    COALESCE(MAX(amount), 0.0) as max_amount,
                    COALESCE(MIN(amount), 0.0) as min_amount
                FROM transactions
                WHERE user_id = ? AND replace(date, ' ', 'T') >= ? AND replace(date, ' ', 'T') <= ? AND is_income = 0 {cat_filter}
                """,
                params,
            ).fetchone()

            inc_params: List[Any] = [user_id, start_date.isoformat(), end_date.isoformat()]
            inc_cat_filter = ""
            if is_income_targeted:
                inc_placeholders = ", ".join("?" for _ in target_cats)
                inc_cat_filter = f" AND LOWER(category) IN ({inc_placeholders})"
                inc_params.extend(c.lower() for c in target_cats)
            inc_row = conn.execute(
                f"""
                SELECT COUNT(*) as inc_count, COALESCE(SUM(amount), 0.0) as total_income
                FROM transactions
                WHERE user_id = ? AND replace(date, ' ', 'T') >= ? AND replace(date, ' ', 'T') <= ? AND is_income = 1 {inc_cat_filter}
                """,
                inc_params,
            ).fetchone()

            breakdown_params = [user_id, start_date.isoformat(), end_date.isoformat()]
            breakdown_filter = ""
            if len(target_cats) > 1:
                placeholders = ", ".join("?" for _ in target_cats)
                breakdown_filter = f" AND LOWER(category) IN ({placeholders})"
                breakdown_params.extend(c.lower() for c in target_cats)

            cat_rows = conn.execute(
                f"""
                SELECT category, SUM(amount) as cat_total, COUNT(*) as cat_count
                FROM transactions
                WHERE user_id = ? AND replace(date, ' ', 'T') >= ? AND replace(date, ' ', 'T') <= ? AND is_income = 0 {breakdown_filter}
                GROUP BY category
                ORDER BY cat_total DESC
                """,
                breakdown_params,
            ).fetchall()

            max_row = conn.execute(
                f"""
                SELECT description, category
                FROM transactions
                WHERE user_id = ? AND replace(date, ' ', 'T') >= ? AND replace(date, ' ', 'T') <= ? AND is_income = 0 {cat_filter}
                ORDER BY amount DESC, date DESC
                LIMIT 1
                """,
                params,
            ).fetchone()

            exp_count = int(exp_row["count"])
            inc_count = int(inc_row["inc_count"])
            total_exp = float(exp_row["total"])
            if target_cats:
                period_exp_row = conn.execute(
                    """
                    SELECT COALESCE(SUM(amount), 0.0) as period_total
                    FROM transactions
                    WHERE user_id = ? AND replace(date, ' ', 'T') >= ? AND replace(date, ' ', 'T') <= ? AND is_income = 0
                    """,
                    (user_id, start_date.isoformat(), end_date.isoformat()),
                ).fetchone()
                raw_period_total = period_exp_row["period_total"] if period_exp_row else total_exp
                period_total_exp = float(raw_period_total)
            else:
                period_total_exp = total_exp
            total_inc = float(inc_row["total_income"])
            savings_base = period_total_exp if (target_cats and not is_income_targeted) else total_exp
            net_savings = total_inc - savings_base
            savings_rate = (net_savings / total_inc * 100) if total_inc > 0 else 0.0
            max_exp_desc = (max_row["description"] or max_row["category"]) if max_row else ""

            return {
                "transaction_count": exp_count,
                "expense_transaction_count": exp_count,
                "income_transaction_count": inc_count,
                "total_transaction_count": exp_count + inc_count,
                "total_expense": total_exp,
                "period_total_expense": period_total_exp,
                "is_scoped_query": bool(target_cats),
                "average_expense": float(exp_row["avg_amount"]),
                "max_expense": float(exp_row["max_amount"]),
                "max_expense_description": max_exp_desc,
                "min_expense": float(exp_row["min_amount"]),
                "total_income": total_inc,
                "net_savings": net_savings,
                "savings_rate_pct": round(savings_rate, 2),
                "category_breakdown": {row["category"]: float(row["cat_total"]) for row in cat_rows},
                "category_counts": {row["category"]: int(row["cat_count"]) for row in cat_rows},
            }

    def delete_transaction(self, user_id: str, transaction_id: str) -> bool:
        with self._connection() as conn:
            cursor = conn.execute(
                "DELETE FROM transactions WHERE user_id = ? AND id = ?",
                (user_id, transaction_id),
            )
            return cursor.rowcount > 0

    def close(self) -> None:
        with self._lock:
            if self._persistent_conn is not None:
                self._persistent_conn.close()
                self._persistent_conn = None


class PostgreSQLDatabaseAdapter(DatabaseAdapter):
    """
    Production PostgreSQL transactional store implementing ADR 0006.
    Supports psycopg (v3) or psycopg2 via lazy driver import.
    """

    table_name: str = "pfm_rag_transactions"

    def __init__(self, dsn: str, auto_init: bool = True, table_name: str = "pfm_rag_transactions"):
        if not dsn:
            raise ValueError("A PostgreSQL DSN connection string is required.")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", str(table_name or "")):
            raise ValueError(f"Invalid PostgreSQL table name: {table_name!r}")
        self.dsn = dsn
        self.table_name = table_name
        self._driver_name, self._driver = self._load_driver()
        if auto_init:
            self._init_db()

    @staticmethod
    def _load_driver() -> tuple[str, Any]:
        try:
            import psycopg
            from psycopg.rows import dict_row

            return "psycopg", (psycopg, dict_row)
        except ImportError:
            pass
        try:
            import psycopg2
            from psycopg2.extras import RealDictCursor

            return "psycopg2", (psycopg2, RealDictCursor)
        except ImportError as exc:
            raise ImportError(
                "PostgreSQLDatabaseAdapter requires 'psycopg[binary]' or 'psycopg2-binary'. "
                "Install with: pip install 'pfm-rag[postgres]'"
            ) from exc

    @contextmanager
    def _connection(self) -> Iterator[Any]:
        if self._driver_name == "psycopg":
            psycopg, dict_row = self._driver
            conn = psycopg.connect(self.dsn, row_factory=dict_row)
        else:
            psycopg2, _ = self._driver
            conn = psycopg2.connect(self.dsn)
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _cursor(self, conn: Any) -> Any:
        if self._driver_name == "psycopg2":
            _, RealDictCursor = self._driver
            return conn.cursor(cursor_factory=RealDictCursor)
        return conn.cursor()

    def _init_db(self) -> None:
        tbl = self.table_name
        with self._connection() as conn:
            with self._cursor(conn) as cur:
                cur.execute(
                    f"""
                    CREATE TABLE IF NOT EXISTS {tbl} (
                        id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        date TIMESTAMP NOT NULL,
                        amount DOUBLE PRECISION NOT NULL,
                        category TEXT NOT NULL,
                        description TEXT DEFAULT '',
                        wallet_type TEXT DEFAULT 'Tiền mặt',
                        is_income BOOLEAN NOT NULL DEFAULT FALSE,
                        metadata JSONB NOT NULL DEFAULT '{{}}'::jsonb,
                        PRIMARY KEY (user_id, id)
                    )
                    """
                )
                cur.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_pg_{tbl}_user_date ON {tbl}(user_id, date)"
                )
                cur.execute(
                    f"CREATE INDEX IF NOT EXISTS idx_pg_{tbl}_user_cat ON {tbl}(user_id, category)"
                )

    @staticmethod
    def _row_to_transaction(row: Dict[str, Any]) -> Transaction:
        raw_meta = row.get("metadata")
        if isinstance(raw_meta, str):
            try:
                metadata = json.loads(raw_meta)
            except (ValueError, TypeError):
                metadata = {}
        elif isinstance(raw_meta, dict):
            metadata = raw_meta
        else:
            metadata = {}

        dt_val = row["date"]
        if isinstance(dt_val, str):
            dt_val = datetime.fromisoformat(dt_val)

        return Transaction(
            id=row["id"],
            user_id=row["user_id"],
            date=dt_val,
            amount=float(row["amount"]),
            category=row["category"],
            description=row.get("description") or "",
            wallet_type=row.get("wallet_type") or "Tiền mặt",
            is_income=bool(row["is_income"]),
            metadata=metadata,
        )

    def save_transactions(self, transactions: List[Transaction]) -> None:
        if not transactions:
            return
        tbl = self.table_name
        with self._connection() as conn:
            with self._cursor(conn) as cur:
                cur.executemany(
                    f"""
                    INSERT INTO {tbl} (
                        id, user_id, date, amount, category, description, wallet_type, is_income, metadata
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                    ON CONFLICT (user_id, id) DO UPDATE SET
                        date = EXCLUDED.date,
                        amount = EXCLUDED.amount,
                        category = EXCLUDED.category,
                        description = EXCLUDED.description,
                        wallet_type = EXCLUDED.wallet_type,
                        is_income = EXCLUDED.is_income,
                        metadata = EXCLUDED.metadata
                    """,
                    [
                        (
                            t.id,
                            t.user_id,
                            t.date,
                            t.amount,
                            t.category,
                            t.description,
                            t.wallet_type,
                            bool(t.is_income),
                            json.dumps(t.metadata, ensure_ascii=False),
                        )
                        for t in transactions
                    ],
                )

    def get_transaction(self, user_id: str, transaction_id: str) -> Optional[Transaction]:
        tbl = self.table_name
        with self._connection() as conn:
            with self._cursor(conn) as cur:
                cur.execute(
                    f"SELECT * FROM {tbl} WHERE user_id = %s AND id = %s",
                    (user_id, transaction_id),
                )
                row = cur.fetchone()
                return self._row_to_transaction(dict(row)) if row else None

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
        query = f"SELECT * FROM {self.table_name} WHERE user_id = %s"
        params: List[Any] = [user_id]

        if start_date:
            query += " AND date >= %s"
            params.append(start_date)
        if end_date:
            query += " AND date <= %s"
            params.append(end_date)

        target_cats = SQLiteDatabaseAdapter._resolve_categories(category, categories)
        if len(target_cats) == 1:
            query += " AND category = %s"
            params.append(target_cats[0])
        elif len(target_cats) > 1:
            placeholders = ", ".join("%s" for _ in target_cats)
            query += f" AND category IN ({placeholders})"
            params.extend(target_cats)

        if expenses_only:
            query += " AND is_income = FALSE"
        if min_amount is not None:
            query += " AND amount >= %s"
            params.append(float(min_amount))
        if max_amount is not None:
            query += " AND amount <= %s"
            params.append(float(max_amount))

        query += " ORDER BY date DESC"

        with self._connection() as conn:
            with self._cursor(conn) as cur:
                cur.execute(query, params)
                rows = cur.fetchall()
                txs = [self._row_to_transaction(dict(r)) for r in rows]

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
        if transaction_ids is not None or any(
            x is not None and x != []
            for x in (keywords, excluded_categories, excluded_keywords, min_amount, max_amount, day_type, weekdays)
        ):
            period_txs = self.get_transactions(user_id, start_date=start_date, end_date=end_date)
            target_cats = SQLiteDatabaseAdapter._resolve_categories(category, categories)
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

        params: List[Any] = [user_id, start_date, end_date]
        target_cats = SQLiteDatabaseAdapter._resolve_categories(category, categories)

        cat_filter = ""
        if len(target_cats) == 1:
            cat_filter = " AND LOWER(category) = LOWER(%s)"
            params.append(target_cats[0])
        elif len(target_cats) > 1:
            placeholders = ", ".join("%s" for _ in target_cats)
            cat_filter = f" AND LOWER(category) IN ({placeholders})"
            params.extend(c.lower() for c in target_cats)

        with self._connection() as conn:
            with self._cursor(conn) as cur:
                cur.execute(
                    f"""
                    SELECT
                        COUNT(*) AS count,
                        COALESCE(SUM(amount), 0.0) AS total,
                        COALESCE(AVG(amount), 0.0) AS avg_amount,
                        COALESCE(MAX(amount), 0.0) AS max_amount,
                        COALESCE(MIN(amount), 0.0) AS min_amount
                    FROM {self.table_name}
                    WHERE user_id = %s AND date >= %s AND date <= %s AND is_income = FALSE {cat_filter}
                    """,
                    params,
                )
                exp_row = cur.fetchone()

                _income_cat_names = {"income", "thu nhập", "thu nhap", "lương", "luong"}
                is_income_targeted = bool(target_cats and any(c.strip().lower() in _income_cat_names for c in target_cats))
                inc_params: List[Any] = [user_id, start_date, end_date]
                inc_cat_filter = ""
                if is_income_targeted:
                    inc_placeholders = ", ".join("%s" for _ in target_cats)
                    inc_cat_filter = f" AND LOWER(category) IN ({inc_placeholders})"
                    inc_params.extend(c.lower() for c in target_cats)
                cur.execute(
                    f"""
                    SELECT COUNT(*) AS inc_count, COALESCE(SUM(amount), 0.0) AS total_income
                    FROM {self.table_name}
                    WHERE user_id = %s AND date >= %s AND date <= %s AND is_income = TRUE {inc_cat_filter}
                    """,
                    inc_params,
                )
                inc_row = cur.fetchone()

                breakdown_params: List[Any] = [user_id, start_date, end_date]
                breakdown_filter = ""
                if len(target_cats) > 1:
                    placeholders = ", ".join("%s" for _ in target_cats)
                    breakdown_filter = f" AND LOWER(category) IN ({placeholders})"
                    breakdown_params.extend(c.lower() for c in target_cats)

                cur.execute(
                    f"""
                    SELECT category, SUM(amount) AS cat_total, COUNT(*) AS cat_count
                    FROM {self.table_name}
                    WHERE user_id = %s AND date >= %s AND date <= %s AND is_income = FALSE {breakdown_filter}
                    GROUP BY category
                    ORDER BY cat_total DESC
                    """,
                    breakdown_params,
                )
                cat_rows = cur.fetchall()

                cur.execute(
                    f"""
                    SELECT description, category
                    FROM {self.table_name}
                    WHERE user_id = %s AND date >= %s AND date <= %s AND is_income = FALSE {cat_filter}
                    ORDER BY amount DESC, date DESC
                    LIMIT 1
                    """,
                    params,
                )
                max_row = cur.fetchone()

                period_exp_row = None
                if target_cats:
                    cur.execute(
                        f"""
                        SELECT COALESCE(SUM(amount), 0.0) AS period_total
                        FROM {self.table_name}
                        WHERE user_id = %s AND date >= %s AND date <= %s AND is_income = FALSE
                        """,
                        (user_id, start_date, end_date),
                    )
                    period_exp_row = cur.fetchone()

        exp_count = int(exp_row["count"])
        raw_inc_cnt = inc_row.get("inc_count", 0) if hasattr(inc_row, "get") else inc_row["inc_count"]
        inc_count = int(raw_inc_cnt or 0)
        total_exp = float(exp_row["total"])
        if period_exp_row:
            raw_pt = period_exp_row.get("period_total") if hasattr(period_exp_row, "get") else period_exp_row["period_total"]
            period_total_exp = float(raw_pt if raw_pt is not None else total_exp)
        else:
            period_total_exp = total_exp
        total_inc = float(inc_row["total_income"])
        savings_base = period_total_exp if (target_cats and not is_income_targeted) else total_exp
        net_savings = total_inc - savings_base
        savings_rate = (net_savings / total_inc * 100) if total_inc > 0 else 0.0
        max_exp_desc = (max_row["description"] or max_row["category"]) if max_row else ""

        return {
            "transaction_count": exp_count,
            "expense_transaction_count": exp_count,
            "income_transaction_count": inc_count,
            "total_transaction_count": exp_count + inc_count,
            "total_expense": total_exp,
            "period_total_expense": period_total_exp,
            "is_scoped_query": bool(target_cats),
            "average_expense": float(exp_row["avg_amount"]),
            "max_expense": float(exp_row["max_amount"]),
            "max_expense_description": max_exp_desc,
            "min_expense": float(exp_row["min_amount"]),
            "total_income": total_inc,
            "net_savings": net_savings,
            "savings_rate_pct": round(savings_rate, 2),
            "category_breakdown": {r["category"]: float(r["cat_total"]) for r in cat_rows},
            "category_counts": {r["category"]: int(r["cat_count"]) for r in cat_rows},
        }

    def delete_transaction(self, user_id: str, transaction_id: str) -> bool:
        tbl = self.table_name
        with self._connection() as conn:
            with self._cursor(conn) as cur:
                cur.execute(
                    f"DELETE FROM {tbl} WHERE user_id = %s AND id = %s",
                    (user_id, transaction_id),
                )
                return cur.rowcount > 0

