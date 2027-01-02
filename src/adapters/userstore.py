"""Transaction store adapters.

Interface:
    add_transaction(user_id, txn) -> None       # txn = {date, description, amount, category, confidence}
    list_transactions(user_id, month=None) -> list[dict]
    summary(user_id, month=None) -> {category: {"total": float, "count": int}}
"""
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
import threading

from pfm_rag.time_utils import today_local


def _month_date_bounds(month: str) -> tuple[str, str] | None:
    """Convert 'YYYY' or 'YYYY-MM' into half-open sargable [start, end) ISO date bounds."""
    s = str(month or "").strip()
    if len(s) == 4 and s.isdigit():
        y = int(s)
        return f"{y:04d}-01-01", f"{y + 1:04d}-01-01"
    if len(s) == 7 and s[4] == "-":
        try:
            y, m = int(s[:4]), int(s[5:7])
            if 1 <= m <= 12:
                ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
                return f"{y:04d}-{m:02d}-01", f"{ny:04d}-{nm:02d}-01"
        except ValueError:
            return None
    return None


MAX_CHAT_HISTORY_MESSAGES = 30
VALID_CHAT_TABS = ("chat", "transaction")
_CHAT_PAYLOAD_EXCLUDED_KEYS = {"id", "sender", "text", "created_at", "tab", "isWelcome"}


def _normalize_chat_tab(tab: str) -> str:
    val = str(tab or "").strip().lower()
    if val not in VALID_CHAT_TABS:
        raise ValueError(f"Unsupported chat tab: {tab!r}")
    return val


def _serialize_chat_message(msg: dict) -> tuple[str, str, str | None] | None:
    if not isinstance(msg, dict) or msg.get("isWelcome"):
        return None
    sender = str(msg.get("sender") or "").strip().lower()
    if sender not in ("user", "bot"):
        return None
    text = str(msg.get("text") or "")
    extras = {
        k: v
        for k, v in msg.items()
        if k not in _CHAT_PAYLOAD_EXCLUDED_KEYS and v is not None
    }
    payload_json = json.dumps(extras, ensure_ascii=False, default=str) if extras else None
    return sender, text, payload_json


def _deserialize_chat_row(row_id, sender: str, text: str, payload_json: str | None, created_at) -> dict:
    item: dict = {
        "id": row_id,
        "sender": sender,
        "text": text or "",
        "created_at": created_at.isoformat() if hasattr(created_at, "isoformat") else str(created_at),
    }
    if payload_json:
        try:
            extras = json.loads(payload_json)
            if isinstance(extras, dict):
                for k, v in extras.items():
                    if k not in ("id", "sender", "text", "created_at"):
                        item[k] = v
        except Exception:
            pass
    return item


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _prepare_override_entry(
    description: str,
    corrected_category: str,
    original_category: str | None = None,
) -> tuple[str, str, str, str | None] | None:
    """Validate and normalize a description/category pair for personal override storage."""
    raw_desc = (description or "").strip()
    target_cat = (corrected_category or "").strip()
    if not raw_desc or not target_cat or target_cat.lower() in ("uncategorized", "none"):
        return None
    from src.nlp.preprocessor import normalize_override_key

    norm_key = normalize_override_key(raw_desc)
    if not norm_key:
        return None
    orig_cat = original_category.strip() if isinstance(original_category, str) and original_category.strip() else None
    return norm_key, raw_desc, target_cat, orig_cat


def _lookup_override_key(description: str) -> str:
    """Compute normalized override lookup key from a transaction description."""
    from src.nlp.preprocessor import normalize_override_key

    return normalize_override_key(description or "")


class PostgresUserStore:
    def __init__(self, url: str, minconn: int = 1, maxconn: int = 10):
        try:
            import psycopg2
        except ImportError:
            raise ImportError("psycopg2 not installed. Run: pip install psycopg2-binary")
        if not url:
            raise ValueError("USERSTORE_POSTGRES_URL must be set for Postgres backend")
        from src.adapters.pg_pool import _get_pool

        self.url = url
        self._minconn = minconn
        self._maxconn = maxconn
        self._psycopg2 = psycopg2
        self._pool = _get_pool(url, minconn=minconn, maxconn=maxconn)
        self._owns_pool = False
        self._init_schema()

    def connection(self):
        """Thread-safe context manager borrowing a healthy autocommit connection from the shared pool."""
        pool = getattr(self, "_pool", None)
        if pool is not None:
            from contextlib import contextmanager

            @contextmanager
            def _borrow():
                conn = pool.getconn()
                broken = False
                try:
                    if conn.closed != 0:
                        broken = True
                        pool.putconn(conn, close=True)
                        conn = pool.getconn()
                        broken = False
                    conn.autocommit = True
                    yield conn
                except (self._psycopg2.OperationalError, self._psycopg2.InterfaceError):
                    broken = True
                    raise
                finally:
                    try:
                        pool.putconn(conn, close=broken or conn.closed != 0)
                    except Exception:
                        pass

            return _borrow()

        from src.adapters.pg_pool import borrow_postgres_conn

        return borrow_postgres_conn(
            self.url,
            minconn=getattr(self, "_minconn", 1),
            maxconn=getattr(self, "_maxconn", 10),
        )

    def close(self) -> None:
        if getattr(self, "_owns_pool", False) and getattr(self, "_pool", None) is not None:
            self._pool.closeall()

    def transaction(self):
        """Context manager executing multiple statements atomically inside one PostgreSQL transaction."""
        from contextlib import contextmanager

        @contextmanager
        def _txn():
            with self.connection() as conn:
                conn.autocommit = False
                try:
                    yield conn
                    conn.commit()
                except Exception:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    raise
                finally:
                    try:
                        conn.autocommit = True
                    except Exception:
                        pass

        return _txn()

    def _init_schema(self):
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    CREATE OR REPLACE FUNCTION update_timestamp_column()
                    RETURNS TRIGGER AS $$
                    BEGIN
                        NEW.updated_at = NOW();
                        RETURN NEW;
                    END;
                    $$ LANGUAGE plpgsql;

                    CREATE TABLE IF NOT EXISTS users (
                        id VARCHAR(64) PRIMARY KEY,
                        username VARCHAR(100) UNIQUE NOT NULL,
                        full_name VARCHAR(255) NOT NULL,
                        password_hash VARCHAR(255) NOT NULL,
                        email VARCHAR(255) UNIQUE,
                        is_active BOOLEAN NOT NULL DEFAULT TRUE,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
                    );
                    DROP TRIGGER IF EXISTS trg_users_updated_at ON users;
                    CREATE TRIGGER trg_users_updated_at
                    BEFORE UPDATE ON users
                    FOR EACH ROW
                    EXECUTE FUNCTION update_timestamp_column();

                    CREATE TABLE IF NOT EXISTS transactions (
                        id BIGSERIAL PRIMARY KEY,
                        user_id VARCHAR(64) NOT NULL,
                        txn_date DATE NOT NULL,
                        description TEXT NOT NULL,
                        amount NUMERIC(14,2) NOT NULL,
                        category VARCHAR(50) NOT NULL DEFAULT 'Other',
                        confidence VARCHAR(20) DEFAULT 'high',
                        engine VARCHAR(50) DEFAULT 'nlp_linear_svc',
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        CONSTRAINT fk_transactions_user
                            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_transactions_user_date ON transactions(user_id, txn_date);
                    CREATE INDEX IF NOT EXISTS idx_transactions_user_category ON transactions(user_id, category);
                    DROP TRIGGER IF EXISTS trg_transactions_updated_at ON transactions;
                    CREATE TRIGGER trg_transactions_updated_at
                    BEFORE UPDATE ON transactions
                    FOR EACH ROW
                    EXECUTE FUNCTION update_timestamp_column();

                    CREATE TABLE IF NOT EXISTS budget_caps (
                        id BIGSERIAL PRIMARY KEY,
                        user_id VARCHAR(64) NOT NULL,
                        category VARCHAR(50) NOT NULL,
                        amount NUMERIC(14,2) NOT NULL CHECK (amount > 0),
                        month VARCHAR(7),
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        CONSTRAINT uq_budget_caps_user_category UNIQUE (user_id, category),
                        CONSTRAINT fk_budget_caps_user
                            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_budget_caps_user ON budget_caps(user_id);
                    DROP TRIGGER IF EXISTS trg_budget_caps_updated_at ON budget_caps;
                    CREATE TRIGGER trg_budget_caps_updated_at
                    BEFORE UPDATE ON budget_caps
                    FOR EACH ROW
                    EXECUTE FUNCTION update_timestamp_column();

                    CREATE TABLE IF NOT EXISTS savings_goals (
                        id VARCHAR(64) PRIMARY KEY,
                        user_id VARCHAR(64) NOT NULL,
                        name VARCHAR(255) NOT NULL,
                        target_amount NUMERIC(14,2) NOT NULL CHECK (target_amount > 0),
                        target_months INTEGER NOT NULL CHECK (target_months >= 1),
                        monthly_required NUMERIC(14,2) NOT NULL CHECK (monthly_required >= 0),
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        CONSTRAINT fk_savings_goals_user
                            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_savings_goals_user_id ON savings_goals(user_id);

                    CREATE TABLE IF NOT EXISTS user_category_overrides (
                        id BIGSERIAL PRIMARY KEY,
                        user_id VARCHAR(64) NOT NULL,
                        normalized_desc TEXT NOT NULL,
                        raw_description TEXT NOT NULL,
                        original_category VARCHAR(50),
                        corrected_category VARCHAR(50) NOT NULL,
                        hit_count INTEGER NOT NULL DEFAULT 1 CHECK (hit_count >= 1),
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        CONSTRAINT uq_user_category_overrides UNIQUE (user_id, normalized_desc),
                        CONSTRAINT fk_user_category_overrides_user
                            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_user_category_overrides_user ON user_category_overrides(user_id);
                    DROP TRIGGER IF EXISTS trg_user_category_overrides_updated_at ON user_category_overrides;
                    CREATE TRIGGER trg_user_category_overrides_updated_at
                    BEFORE UPDATE ON user_category_overrides
                    FOR EACH ROW
                    EXECUTE FUNCTION update_timestamp_column();

                    CREATE TABLE IF NOT EXISTS chat_messages (
                        id BIGSERIAL PRIMARY KEY,
                        user_id VARCHAR(64) NOT NULL,
                        tab VARCHAR(20) NOT NULL CHECK (tab IN ('chat', 'transaction')),
                        sender VARCHAR(10) NOT NULL CHECK (sender IN ('user', 'bot')),
                        text TEXT NOT NULL DEFAULT '',
                        payload_json TEXT,
                        created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                        CONSTRAINT fk_chat_messages_user
                            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_chat_messages_user_tab_id
                        ON chat_messages(user_id, tab, id DESC);
                """)

    def add_transaction(self, user_id: str, txn: dict) -> dict:
        date_val = txn.get("date") or txn.get("txn_date")
        if not date_val:
            date_val = today_local().isoformat()
        description = txn.get("description", "")
        amount = float(txn.get("amount", 0.0))
        category = txn.get("category") or "Other"
        confidence = txn.get("confidence") or "high"
        engine = txn.get("engine") or "nlp_linear_svc"

        sql = """
            INSERT INTO transactions (user_id, txn_date, description, amount, category, confidence, engine)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id, txn_date, description, amount, category, confidence, engine, created_at, updated_at
        """
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (user_id, date_val, description, amount, category, confidence, engine))
                r = cur.fetchone()
                item = {
                    "id": r[0],
                    "date": str(r[1]),
                    "description": r[2],
                    "amount": float(r[3]),
                    "category": r[4],
                    "confidence": r[5],
                    "engine": r[6],
                    "created_at": r[7].isoformat() if hasattr(r[7], "isoformat") else str(r[7]),
                    "updated_at": r[8].isoformat() if hasattr(r[8], "isoformat") else str(r[8]),
                }
                txn["id"] = item["id"]
                return item

    def add_transactions_batch(self, user_id: str, txns: list[dict]) -> list[dict]:
        """Atomically insert multiple transactions inside a single PostgreSQL transaction."""
        if not txns:
            return []
        sql = """
            INSERT INTO transactions (user_id, txn_date, description, amount, category, confidence, engine)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            RETURNING id, txn_date, description, amount, category, confidence, engine, created_at, updated_at
        """
        created_items: list[dict] = []
        with self.transaction() as conn:
            with conn.cursor() as cur:
                for txn in txns:
                    date_val = txn.get("date") or txn.get("txn_date") or today_local().isoformat()
                    description = txn.get("description", "")
                    amount = float(txn.get("amount", 0.0))
                    category = txn.get("category") or "Other"
                    confidence = txn.get("confidence") or "high"
                    engine = txn.get("engine") or "nlp_linear_svc"
                    cur.execute(sql, (user_id, date_val, description, amount, category, confidence, engine))
                    r = cur.fetchone()
                    item = {
                        "id": r[0],
                        "date": str(r[1]),
                        "description": r[2],
                        "amount": float(r[3]),
                        "category": r[4],
                        "confidence": r[5],
                        "engine": r[6],
                        "created_at": r[7].isoformat() if hasattr(r[7], "isoformat") else str(r[7]),
                        "updated_at": r[8].isoformat() if hasattr(r[8], "isoformat") else str(r[8]),
                    }
                    txn["id"] = item["id"]
                    created_items.append(item)
        return created_items

    def get_transaction(self, user_id: str, transaction_id: str | int) -> dict | None:
        try:
            tid = int(transaction_id)
        except (ValueError, TypeError):
            return None
        sql = """
            SELECT id, txn_date, description, amount, category, confidence, engine, created_at, updated_at
            FROM transactions
            WHERE user_id = %s AND id = %s
        """
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (user_id, tid))
                r = cur.fetchone()
                if not r:
                    return None
                return {
                    "id": r[0],
                    "date": str(r[1]),
                    "description": r[2],
                    "amount": float(r[3]),
                    "category": r[4],
                    "confidence": r[5],
                    "engine": r[6],
                    "created_at": r[7].isoformat() if hasattr(r[7], "isoformat") else str(r[7]),
                    "updated_at": r[8].isoformat() if hasattr(r[8], "isoformat") else str(r[8]),
                }

    def count_transactions(
        self,
        user_id: str,
        month: str | None = None,
        category: str | None = None,
        search: str | None = None,
    ) -> int:
        sql = "SELECT COUNT(*) FROM transactions WHERE user_id = %s"
        params: list = [user_id]
        if month:
            bounds = _month_date_bounds(month)
            if len(month) == 10:
                sql += " AND txn_date = %s"
                params.append(month)
            elif bounds is not None:
                sql += " AND txn_date >= %s AND txn_date < %s"
                params.extend(bounds)
            elif len(month) == 4:
                sql += " AND to_char(txn_date, 'YYYY') = %s"
                params.append(month)
            else:
                sql += " AND to_char(txn_date, 'YYYY-MM') = %s"
                params.append(month)
        if category:
            sql += " AND LOWER(category) = LOWER(%s)"
            params.append(category)
        if search:
            sql += " AND (LOWER(description) LIKE LOWER(%s) OR LOWER(category) LIKE LOWER(%s))"
            like_val = f"%{search.strip()}%"
            params.extend([like_val, like_val])
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                r = cur.fetchone()
                return int(r[0]) if r else 0

    def list_transactions(
        self,
        user_id: str,
        month: str | None = None,
        category: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
        search: str | None = None,
    ) -> list[dict]:
        sql = """
            SELECT id, txn_date, description, amount, category, confidence, engine, created_at, updated_at
            FROM transactions
            WHERE user_id = %s
        """
        params: list = [user_id]
        if month:
            bounds = _month_date_bounds(month)
            if len(month) == 10:
                sql += " AND txn_date = %s"
                params.append(month)
            elif bounds is not None:
                sql += " AND txn_date >= %s AND txn_date < %s"
                params.extend(bounds)
            elif len(month) == 4:
                sql += " AND to_char(txn_date, 'YYYY') = %s"
                params.append(month)
            else:
                sql += " AND to_char(txn_date, 'YYYY-MM') = %s"
                params.append(month)
        if category:
            sql += " AND LOWER(category) = LOWER(%s)"
            params.append(category)
        if search:
            sql += " AND (LOWER(description) LIKE LOWER(%s) OR LOWER(category) LIKE LOWER(%s))"
            like_val = f"%{search.strip()}%"
            params.extend([like_val, like_val])
        sql += " ORDER BY txn_date DESC, id DESC"
        if limit is not None:
            sql += " LIMIT %s"
            params.append(limit)
        if offset is not None:
            sql += " OFFSET %s"
            params.append(offset)

        with self.connection() as conn:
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
                        "created_at": r[7].isoformat() if hasattr(r[7], "isoformat") else str(r[7]),
                        "updated_at": r[8].isoformat() if hasattr(r[8], "isoformat") else str(r[8]),
                    }
                    for r in cur.fetchall()
                ]

    def summary(self, user_id: str, month: str | None = None) -> dict:
        sql = "SELECT category, SUM(amount), COUNT(*) FROM transactions WHERE user_id = %s"
        params: list = [user_id]
        if month:
            bounds = _month_date_bounds(month)
            if len(month) == 10:
                sql += " AND txn_date = %s"
                params.append(month)
            elif bounds is not None:
                sql += " AND txn_date >= %s AND txn_date < %s"
                params.extend(bounds)
            elif len(month) == 4:
                sql += " AND to_char(txn_date, 'YYYY') = %s"
                params.append(month)
            else:
                sql += " AND to_char(txn_date, 'YYYY-MM') = %s"
                params.append(month)
        sql += " GROUP BY category"
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                return {r[0]: {"total": float(r[1]), "count": int(r[2])} for r in cur.fetchall()}

    def monthly_trends(self, user_id: str, year: str | None = None) -> tuple[list[str], list[dict]]:
        """Aggregate monthly income/expense/net in SQL (refunds on pure expense categories offset expense, not income)."""
        sql = """
            WITH per_cat AS (
                SELECT
                    to_char(txn_date, 'YYYY-MM') AS ym,
                    LOWER(category) AS cat_low,
                    SUM(CASE WHEN amount > 0 THEN ABS(amount) ELSE 0 END) AS pos_sum,
                    SUM(CASE WHEN amount < 0 THEN ABS(amount) ELSE 0 END) AS neg_sum,
                    SUM(-amount) AS net_exp
                FROM transactions
                WHERE user_id = %s
                GROUP BY ym, LOWER(category)
            )
            SELECT
                ym,
                COALESCE(SUM(
                    CASE
                        WHEN cat_low = 'income' THEN pos_sum + neg_sum
                        WHEN cat_low IN ('food','transport','shopping','utilities','entertainment','health','subscriptions') THEN 0
                        ELSE pos_sum
                    END
                ), 0) AS inc,
                COALESCE(SUM(
                    CASE
                        WHEN cat_low = 'income' THEN 0
                        WHEN cat_low IN ('food','transport','shopping','utilities','entertainment','health','subscriptions') THEN GREATEST(0, net_exp)
                        ELSE neg_sum
                    END
                ), 0) AS exp
            FROM per_cat
            GROUP BY ym
            ORDER BY ym ASC
        """
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (user_id,))
                rows = cur.fetchall()
        available_months = [str(r[0]) for r in rows if r[0]]
        if year and len(str(year)) == 4 and str(year).isdigit():
            selected = [(str(r[0]), float(r[1]), float(r[2])) for r in rows if str(r[0] or "").startswith(f"{year}-")]
        else:
            selected = [(str(r[0]), float(r[1]), float(r[2])) for r in rows[-12:] if r[0]]
        trends = [
            {
                "month": m,
                "income": round(inc, 2),
                "expense": round(exp, 2),
                "net": round(inc - exp, 2),
            }
            for m, inc, exp in selected
        ]
        return available_months, trends

    def update_transaction(self, user_id: str, transaction_id: str | int, updates: dict) -> dict:
        if not updates:
            return {}
        try:
            tid = int(transaction_id)
        except (ValueError, TypeError):
            return {}

        field_map = {
            "date": "txn_date",
            "txn_date": "txn_date",
            "description": "description",
            "amount": "amount",
            "category": "category",
            "confidence": "confidence",
            "engine": "engine",
        }

        expr_parts = []
        params = []
        for key, val in updates.items():
            if key in field_map:
                col = field_map[key]
                expr_parts.append(f"{col} = %s")
                if key in ("amount",) and val is not None:
                    params.append(float(val))
                else:
                    params.append(val)

        if not expr_parts:
            return {}

        params.extend([user_id, tid])
        sql = f"""
            UPDATE transactions
            SET {', '.join(expr_parts)}, updated_at = NOW()
            WHERE user_id = %s AND id = %s
            RETURNING id, txn_date, description, amount, category, confidence, engine, created_at, updated_at
        """
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                r = cur.fetchone()
                if r:
                    return {
                        "id": r[0],
                        "date": str(r[1]),
                        "description": r[2],
                        "amount": float(r[3]),
                        "category": r[4],
                        "confidence": r[5],
                        "engine": r[6],
                        "created_at": r[7].isoformat() if hasattr(r[7], "isoformat") else str(r[7]),
                        "updated_at": r[8].isoformat() if hasattr(r[8], "isoformat") else str(r[8]),
                    }
        return {}

    def delete_transaction(self, user_id: str, transaction_id: str | int) -> bool:
        try:
            tid = int(transaction_id)
        except (ValueError, TypeError):
            return False
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM transactions WHERE user_id = %s AND id = %s", (user_id, tid))
                return cur.rowcount > 0

    def save_category_override(
        self,
        user_id: str,
        description: str,
        corrected_category: str,
        original_category: str | None = None,
    ) -> dict | None:
        prepared = _prepare_override_entry(description, corrected_category, original_category)
        if not prepared:
            return None
        norm_key, raw_desc, target_cat, orig_cat = prepared
        sql = """
            INSERT INTO user_category_overrides
                (user_id, normalized_desc, raw_description, original_category, corrected_category, hit_count)
            VALUES (%s, %s, %s, %s, %s, 1)
            ON CONFLICT (user_id, normalized_desc)
            DO UPDATE SET
                raw_description = EXCLUDED.raw_description,
                original_category = COALESCE(EXCLUDED.original_category, user_category_overrides.original_category),
                corrected_category = EXCLUDED.corrected_category,
                hit_count = user_category_overrides.hit_count + 1,
                updated_at = NOW()
            RETURNING id, normalized_desc, raw_description, original_category, corrected_category, hit_count, updated_at
        """
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (user_id, norm_key, raw_desc, orig_cat, target_cat))
                r = cur.fetchone()
                if not r:
                    return None
                return {
                    "id": r[0],
                    "normalized_desc": r[1],
                    "raw_description": r[2],
                    "original_category": r[3],
                    "category": r[4],
                    "corrected_category": r[4],
                    "hit_count": int(r[5]),
                    "updated_at": r[6].isoformat() if hasattr(r[6], "isoformat") else str(r[6]),
                }

    def lookup_category_override(self, user_id: str, description: str) -> dict | None:
        norm_key = _lookup_override_key(description)
        if not norm_key:
            return None
        sql = """
            SELECT id, normalized_desc, raw_description, original_category, corrected_category, hit_count, updated_at
            FROM user_category_overrides
            WHERE user_id = %s AND normalized_desc = %s
        """
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (user_id, norm_key))
                r = cur.fetchone()
                if not r:
                    return None
                return {
                    "id": r[0],
                    "normalized_desc": r[1],
                    "raw_description": r[2],
                    "original_category": r[3],
                    "category": r[4],
                    "corrected_category": r[4],
                    "hit_count": int(r[5]),
                    "updated_at": r[6].isoformat() if hasattr(r[6], "isoformat") else str(r[6]),
                }

    def list_category_overrides(self, user_id: str) -> list[dict]:
        sql = """
            SELECT id, normalized_desc, raw_description, original_category, corrected_category, hit_count, updated_at
            FROM user_category_overrides
            WHERE user_id = %s
            ORDER BY updated_at DESC, id DESC
        """
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (user_id,))
                return [
                    {
                        "id": r[0],
                        "normalized_desc": r[1],
                        "raw_description": r[2],
                        "original_category": r[3],
                        "category": r[4],
                        "corrected_category": r[4],
                        "hit_count": int(r[5]),
                        "updated_at": r[6].isoformat() if hasattr(r[6], "isoformat") else str(r[6]),
                    }
                    for r in cur.fetchall()
                ]

    def delete_category_override(self, user_id: str, override_id: str | int) -> bool:
        try:
            oid = int(override_id)
        except (ValueError, TypeError):
            return False
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM user_category_overrides WHERE user_id = %s AND id = %s", (user_id, oid))
                return cur.rowcount > 0

    def list_chat_history(
        self,
        user_id: str,
        tab: str,
        limit: int = MAX_CHAT_HISTORY_MESSAGES,
    ) -> list[dict]:
        norm_tab = _normalize_chat_tab(tab)
        eff_limit = max(1, min(int(limit or MAX_CHAT_HISTORY_MESSAGES), MAX_CHAT_HISTORY_MESSAGES))
        sql = """
            SELECT id, sender, text, payload_json, created_at
            FROM chat_messages
            WHERE user_id = %s AND tab = %s
            ORDER BY id DESC
            LIMIT %s
        """
        with self.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, (user_id, norm_tab, eff_limit))
                rows = cur.fetchall()
        rows.reverse()
        return [_deserialize_chat_row(r[0], r[1], r[2], r[3], r[4]) for r in rows]

    def append_chat_messages(
        self,
        user_id: str,
        tab: str,
        messages: list[dict],
        max_messages: int = MAX_CHAT_HISTORY_MESSAGES,
    ) -> list[dict]:
        norm_tab = _normalize_chat_tab(tab)
        eff_max = max(1, min(int(max_messages or MAX_CHAT_HISTORY_MESSAGES), MAX_CHAT_HISTORY_MESSAGES))
        serialized = [s for m in (messages or []) if (s := _serialize_chat_message(m)) is not None]
        if not serialized:
            return self.list_chat_history(user_id, norm_tab, limit=eff_max)
        serialized = serialized[-eff_max:]
        with self.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtext(%s))",
                    (f"chat_history:{user_id}:{norm_tab}",),
                )
                for sender, text, payload_json in serialized:
                    cur.execute(
                        """
                        INSERT INTO chat_messages (user_id, tab, sender, text, payload_json)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (user_id, norm_tab, sender, text, payload_json),
                    )
                cur.execute(
                    """
                    DELETE FROM chat_messages
                    WHERE user_id = %s AND tab = %s
                      AND id NOT IN (
                          SELECT id FROM chat_messages
                          WHERE user_id = %s AND tab = %s
                          ORDER BY id DESC
                          LIMIT %s
                      )
                    """,
                    (user_id, norm_tab, user_id, norm_tab, eff_max),
                )
        return self.list_chat_history(user_id, norm_tab, limit=eff_max)

    def replace_chat_history(
        self,
        user_id: str,
        tab: str,
        messages: list[dict],
        max_messages: int = MAX_CHAT_HISTORY_MESSAGES,
    ) -> list[dict]:
        norm_tab = _normalize_chat_tab(tab)
        eff_max = max(1, min(int(max_messages or MAX_CHAT_HISTORY_MESSAGES), MAX_CHAT_HISTORY_MESSAGES))
        serialized = [s for m in (messages or []) if (s := _serialize_chat_message(m)) is not None][-eff_max:]
        with self.transaction() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT pg_advisory_xact_lock(hashtext(%s))",
                    (f"chat_history:{user_id}:{norm_tab}",),
                )
                cur.execute(
                    "DELETE FROM chat_messages WHERE user_id = %s AND tab = %s",
                    (user_id, norm_tab),
                )
                for sender, text, payload_json in serialized:
                    cur.execute(
                        """
                        INSERT INTO chat_messages (user_id, tab, sender, text, payload_json)
                        VALUES (%s, %s, %s, %s, %s)
                        """,
                        (user_id, norm_tab, sender, text, payload_json),
                    )
        return self.list_chat_history(user_id, norm_tab, limit=eff_max)

    def clear_chat_history(self, user_id: str, tab: str | None = None) -> int:
        with self.transaction() as conn:
            with conn.cursor() as cur:
                if tab is not None:
                    norm_tab = _normalize_chat_tab(tab)
                    cur.execute(
                        "SELECT pg_advisory_xact_lock(hashtext(%s))",
                        (f"chat_history:{user_id}:{norm_tab}",),
                    )
                    cur.execute(
                        "DELETE FROM chat_messages WHERE user_id = %s AND tab = %s",
                        (user_id, norm_tab),
                    )
                else:
                    for t_name in VALID_CHAT_TABS:
                        cur.execute(
                            "SELECT pg_advisory_xact_lock(hashtext(%s))",
                            (f"chat_history:{user_id}:{t_name}",),
                        )
                    cur.execute("DELETE FROM chat_messages WHERE user_id = %s", (user_id,))
                return cur.rowcount


class SQLiteUserStore:
    def __init__(self, db_path: str):
        import sqlite3
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(db_path, check_same_thread=False)
        self.conn.create_function("LOWER", 1, lambda s: s.lower() if isinstance(s, str) else s)
        self._init_schema()

    def _init_schema(self):
        self.conn.executescript("""
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                txn_date TEXT NOT NULL,
                description TEXT,
                amount REAL,
                category TEXT,
                confidence TEXT,
                engine TEXT DEFAULT 'nlp_linear_svc',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS txn_user_date_idx ON transactions(user_id, txn_date);
            CREATE INDEX IF NOT EXISTS txn_user_cat_idx ON transactions(user_id, category);

            CREATE TABLE IF NOT EXISTS user_category_overrides (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                normalized_desc TEXT NOT NULL,
                raw_description TEXT NOT NULL,
                original_category TEXT,
                corrected_category TEXT NOT NULL,
                hit_count INTEGER NOT NULL DEFAULT 1,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP,
                updated_at TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(user_id, normalized_desc)
            );
            CREATE INDEX IF NOT EXISTS idx_user_category_overrides_user ON user_category_overrides(user_id);

            CREATE TABLE IF NOT EXISTS chat_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id TEXT NOT NULL,
                tab TEXT NOT NULL CHECK (tab IN ('chat', 'transaction')),
                sender TEXT NOT NULL CHECK (sender IN ('user', 'bot')),
                text TEXT NOT NULL DEFAULT '',
                payload_json TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE INDEX IF NOT EXISTS idx_chat_messages_user_tab_id
                ON chat_messages(user_id, tab, id DESC);
        """)
        txn_cols = {r[1] for r in self.conn.execute("PRAGMA table_info(transactions)").fetchall()}
        if "engine" not in txn_cols:
            self.conn.execute("ALTER TABLE transactions ADD COLUMN engine TEXT DEFAULT 'nlp_linear_svc'")
        if "updated_at" not in txn_cols:
            self.conn.execute("ALTER TABLE transactions ADD COLUMN updated_at TEXT")
        self.conn.commit()

    def add_transaction(self, user_id: str, txn: dict) -> dict:
        date_val = txn.get("date") or txn.get("txn_date")
        if not date_val:
            date_val = today_local().isoformat()
        description = txn.get("description", "")
        amount = float(txn.get("amount", 0.0))
        category = txn.get("category") or "Other"
        confidence = txn.get("confidence") or "high"
        engine = txn.get("engine") or "nlp_linear_svc"

        with self._lock:
            cur = self.conn.execute(
                "INSERT INTO transactions (user_id, txn_date, description, amount, category, confidence, engine) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (user_id, date_val, description, amount, category, confidence, engine),
            )
            self.conn.commit()
            inserted_id = cur.lastrowid
        txn["id"] = inserted_id
        return {
            "id": inserted_id,
            "date": date_val,
            "description": description,
            "amount": amount,
            "category": category,
            "confidence": confidence,
            "engine": engine,
        }

    def add_transactions_batch(self, user_id: str, txns: list[dict]) -> list[dict]:
        """Atomically insert multiple transactions inside a single SQLite transaction."""
        if not txns:
            return []
        created_items: list[dict] = []
        with self._lock:
            try:
                for txn in txns:
                    date_val = txn.get("date") or txn.get("txn_date") or today_local().isoformat()
                    description = txn.get("description", "")
                    amount = float(txn.get("amount", 0.0))
                    category = txn.get("category") or "Other"
                    confidence = txn.get("confidence") or "high"
                    engine = txn.get("engine") or "nlp_linear_svc"
                    cur = self.conn.execute(
                        "INSERT INTO transactions (user_id, txn_date, description, amount, category, confidence, engine) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)",
                        (user_id, date_val, description, amount, category, confidence, engine),
                    )
                    inserted_id = cur.lastrowid
                    txn["id"] = inserted_id
                    created_items.append({
                        "id": inserted_id,
                        "date": date_val,
                        "description": description,
                        "amount": amount,
                        "category": category,
                        "confidence": confidence,
                        "engine": engine,
                    })
                self.conn.commit()
            except Exception:
                try:
                    self.conn.rollback()
                except Exception:
                    pass
                raise
        return created_items

    def get_transaction(self, user_id: str, transaction_id: str | int) -> dict | None:
        try:
            tid = int(transaction_id)
        except (ValueError, TypeError):
            return None
        with self._lock:
            cur = self.conn.execute(
                "SELECT id, txn_date, description, amount, category, confidence, engine, created_at, updated_at "
                "FROM transactions WHERE user_id = ? AND id = ?",
                (user_id, tid),
            )
            r = cur.fetchone()
        if not r:
            return None
        return {
            "id": r[0],
            "date": str(r[1]),
            "description": r[2],
            "amount": float(r[3]),
            "category": r[4],
            "confidence": r[5],
            "engine": r[6],
            "created_at": str(r[7]),
            "updated_at": str(r[8]),
        }

    def count_transactions(
        self,
        user_id: str,
        month: str | None = None,
        category: str | None = None,
        search: str | None = None,
    ) -> int:
        sql = "SELECT COUNT(*) FROM transactions WHERE user_id = ?"
        params: list = [user_id]
        if month:
            if len(month) == 10:
                sql += " AND txn_date = ?"
            elif len(month) == 4:
                sql += " AND substr(txn_date, 1, 4) = ?"
            else:
                sql += " AND substr(txn_date, 1, 7) = ?"
            params.append(month)
        if category:
            sql += " AND LOWER(category) = LOWER(?)"
            params.append(category)
        if search:
            sql += " AND (LOWER(description) LIKE LOWER(?) OR LOWER(category) LIKE LOWER(?))"
            like_val = f"%{search.strip()}%"
            params.extend([like_val, like_val])
        with self._lock:
            cur = self.conn.execute(sql, params)
            r = cur.fetchone()
        return int(r[0]) if r else 0

    def list_transactions(
        self,
        user_id: str,
        month: str | None = None,
        category: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
        search: str | None = None,
    ) -> list[dict]:
        sql = (
            "SELECT id, txn_date, description, amount, category, confidence, engine, created_at, updated_at "
            "FROM transactions WHERE user_id = ?"
        )
        params: list = [user_id]
        if month:
            if len(month) == 10:
                sql += " AND txn_date = ?"
            elif len(month) == 4:
                sql += " AND substr(txn_date, 1, 4) = ?"
            else:
                sql += " AND substr(txn_date, 1, 7) = ?"
            params.append(month)
        if category:
            sql += " AND LOWER(category) = LOWER(?)"
            params.append(category)
        if search:
            sql += " AND (LOWER(description) LIKE LOWER(?) OR LOWER(category) LIKE LOWER(?))"
            like_val = f"%{search.strip()}%"
            params.extend([like_val, like_val])
        sql += " ORDER BY txn_date DESC, id DESC"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        if offset is not None:
            sql += " OFFSET ?"
            params.append(offset)
        with self._lock:
            cur = self.conn.execute(sql, params)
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
                "created_at": str(r[7]),
                "updated_at": str(r[8]),
            }
            for r in rows
        ]

    def summary(self, user_id: str, month: str | None = None) -> dict:
        return _aggregate(self.list_transactions(user_id, month))

    def monthly_trends(self, user_id: str, year: str | None = None) -> tuple[list[str], list[dict]]:
        """Aggregate monthly income/expense/net in SQL (refunds on pure expense categories offset expense, not income)."""
        sql = """
            WITH per_cat AS (
                SELECT
                    substr(txn_date, 1, 7) AS ym,
                    LOWER(category) AS cat_low,
                    SUM(CASE WHEN amount > 0 THEN ABS(amount) ELSE 0 END) AS pos_sum,
                    SUM(CASE WHEN amount < 0 THEN ABS(amount) ELSE 0 END) AS neg_sum,
                    SUM(-amount) AS net_exp
                FROM transactions
                WHERE user_id = ? AND length(txn_date) >= 7
                GROUP BY ym, LOWER(category)
            )
            SELECT
                ym,
                COALESCE(SUM(
                    CASE
                        WHEN cat_low = 'income' THEN pos_sum + neg_sum
                        WHEN cat_low IN ('food','transport','shopping','utilities','entertainment','health','subscriptions') THEN 0
                        ELSE pos_sum
                    END
                ), 0) AS inc,
                COALESCE(SUM(
                    CASE
                        WHEN cat_low = 'income' THEN 0
                        WHEN cat_low IN ('food','transport','shopping','utilities','entertainment','health','subscriptions') THEN MAX(0, net_exp)
                        ELSE neg_sum
                    END
                ), 0) AS exp
            FROM per_cat
            GROUP BY ym
            ORDER BY ym ASC
        """
        with self._lock:
            rows = self.conn.execute(sql, (user_id,)).fetchall()
        available_months = [str(r[0]) for r in rows if r[0]]
        if year and len(str(year)) == 4 and str(year).isdigit():
            selected = [(str(r[0]), float(r[1]), float(r[2])) for r in rows if str(r[0] or "").startswith(f"{year}-")]
        else:
            selected = [(str(r[0]), float(r[1]), float(r[2])) for r in rows[-12:] if r[0]]
        trends = [
            {
                "month": m,
                "income": round(inc, 2),
                "expense": round(exp, 2),
                "net": round(inc - exp, 2),
            }
            for m, inc, exp in selected
        ]
        return available_months, trends

    def update_transaction(self, user_id: str, transaction_id: str | int, updates: dict) -> dict:
        if not updates:
            return {}
        try:
            tid = int(transaction_id)
        except (ValueError, TypeError):
            return {}
        field_map = {
            "date": "txn_date",
            "txn_date": "txn_date",
            "description": "description",
            "amount": "amount",
            "category": "category",
            "confidence": "confidence",
            "engine": "engine",
        }
        expr_parts = []
        params = []
        for key, val in updates.items():
            if key in field_map:
                expr_parts.append(f"{field_map[key]} = ?")
                if key in ("amount",) and val is not None:
                    params.append(float(val))
                else:
                    params.append(val)
        if not expr_parts:
            return {}
        expr_parts.append("updated_at = CURRENT_TIMESTAMP")
        sql = f"UPDATE transactions SET {', '.join(expr_parts)} WHERE user_id = ? AND id = ?"
        params.extend([user_id, tid])
        with self._lock:
            cur = self.conn.execute(sql, params)
            self.conn.commit()
            if cur.rowcount == 0:
                return {}
        return self.get_transaction(user_id, tid) or {}

    def delete_transaction(self, user_id: str, transaction_id: str | int) -> bool:
        try:
            tid = int(transaction_id)
        except (ValueError, TypeError):
            return False
        with self._lock:
            cur = self.conn.execute("DELETE FROM transactions WHERE user_id = ? AND id = ?", (user_id, tid))
            self.conn.commit()
            return cur.rowcount > 0

    def save_category_override(
        self,
        user_id: str,
        description: str,
        corrected_category: str,
        original_category: str | None = None,
    ) -> dict | None:
        prepared = _prepare_override_entry(description, corrected_category, original_category)
        if not prepared:
            return None
        norm_key, raw_desc, target_cat, orig_cat = prepared
        with self._lock:
            self.conn.execute(
                """
                INSERT INTO user_category_overrides
                    (user_id, normalized_desc, raw_description, original_category, corrected_category, hit_count)
                VALUES (?, ?, ?, ?, ?, 1)
                ON CONFLICT(user_id, normalized_desc)
                DO UPDATE SET
                    raw_description = excluded.raw_description,
                    original_category = COALESCE(excluded.original_category, user_category_overrides.original_category),
                    corrected_category = excluded.corrected_category,
                    hit_count = user_category_overrides.hit_count + 1,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (user_id, norm_key, raw_desc, orig_cat, target_cat),
            )
            self.conn.commit()
        return self.lookup_category_override(user_id, description)

    def lookup_category_override(self, user_id: str, description: str) -> dict | None:
        norm_key = _lookup_override_key(description)
        if not norm_key:
            return None
        with self._lock:
            cur = self.conn.execute(
                "SELECT id, normalized_desc, raw_description, original_category, corrected_category, hit_count, updated_at "
                "FROM user_category_overrides WHERE user_id = ? AND normalized_desc = ?",
                (user_id, norm_key),
            )
            r = cur.fetchone()
        if not r:
            return None
        return {
            "id": r[0],
            "normalized_desc": r[1],
            "raw_description": r[2],
            "original_category": r[3],
            "category": r[4],
            "corrected_category": r[4],
            "hit_count": int(r[5]),
            "updated_at": str(r[6]),
        }

    def list_category_overrides(self, user_id: str) -> list[dict]:
        with self._lock:
            cur = self.conn.execute(
                "SELECT id, normalized_desc, raw_description, original_category, corrected_category, hit_count, updated_at "
                "FROM user_category_overrides WHERE user_id = ? ORDER BY updated_at DESC, id DESC",
                (user_id,),
            )
            rows = cur.fetchall()
        return [
            {
                "id": r[0],
                "normalized_desc": r[1],
                "raw_description": r[2],
                "original_category": r[3],
                "category": r[4],
                "corrected_category": r[4],
                "hit_count": int(r[5]),
                "updated_at": str(r[6]),
            }
            for r in rows
        ]

    def delete_category_override(self, user_id: str, override_id: str | int) -> bool:
        try:
            oid = int(override_id)
        except (ValueError, TypeError):
            return False
        with self._lock:
            cur = self.conn.execute(
                "DELETE FROM user_category_overrides WHERE user_id = ? AND id = ?",
                (user_id, oid),
            )
            self.conn.commit()
            return cur.rowcount > 0

    def list_chat_history(
        self,
        user_id: str,
        tab: str,
        limit: int = MAX_CHAT_HISTORY_MESSAGES,
    ) -> list[dict]:
        norm_tab = _normalize_chat_tab(tab)
        eff_limit = max(1, min(int(limit or MAX_CHAT_HISTORY_MESSAGES), MAX_CHAT_HISTORY_MESSAGES))
        with self._lock:
            cur = self.conn.execute(
                "SELECT id, sender, text, payload_json, created_at "
                "FROM chat_messages WHERE user_id = ? AND tab = ? "
                "ORDER BY id DESC LIMIT ?",
                (user_id, norm_tab, eff_limit),
            )
            rows = cur.fetchall()
        rows.reverse()
        return [_deserialize_chat_row(r[0], r[1], r[2], r[3], r[4]) for r in rows]

    def append_chat_messages(
        self,
        user_id: str,
        tab: str,
        messages: list[dict],
        max_messages: int = MAX_CHAT_HISTORY_MESSAGES,
    ) -> list[dict]:
        norm_tab = _normalize_chat_tab(tab)
        eff_max = max(1, min(int(max_messages or MAX_CHAT_HISTORY_MESSAGES), MAX_CHAT_HISTORY_MESSAGES))
        serialized = [s for m in (messages or []) if (s := _serialize_chat_message(m)) is not None]
        if not serialized:
            return self.list_chat_history(user_id, norm_tab, limit=eff_max)
        serialized = serialized[-eff_max:]
        with self._lock:
            for sender, text, payload_json in serialized:
                self.conn.execute(
                    "INSERT INTO chat_messages (user_id, tab, sender, text, payload_json) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (user_id, norm_tab, sender, text, payload_json),
                )
            self.conn.execute(
                "DELETE FROM chat_messages "
                "WHERE user_id = ? AND tab = ? "
                "AND id NOT IN ("
                "  SELECT id FROM chat_messages WHERE user_id = ? AND tab = ? "
                "  ORDER BY id DESC LIMIT ?"
                ")",
                (user_id, norm_tab, user_id, norm_tab, eff_max),
            )
            self.conn.commit()
        return self.list_chat_history(user_id, norm_tab, limit=eff_max)

    def replace_chat_history(
        self,
        user_id: str,
        tab: str,
        messages: list[dict],
        max_messages: int = MAX_CHAT_HISTORY_MESSAGES,
    ) -> list[dict]:
        norm_tab = _normalize_chat_tab(tab)
        eff_max = max(1, min(int(max_messages or MAX_CHAT_HISTORY_MESSAGES), MAX_CHAT_HISTORY_MESSAGES))
        serialized = [s for m in (messages or []) if (s := _serialize_chat_message(m)) is not None][-eff_max:]
        with self._lock:
            self.conn.execute(
                "DELETE FROM chat_messages WHERE user_id = ? AND tab = ?",
                (user_id, norm_tab),
            )
            for sender, text, payload_json in serialized:
                self.conn.execute(
                    "INSERT INTO chat_messages (user_id, tab, sender, text, payload_json) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (user_id, norm_tab, sender, text, payload_json),
                )
            self.conn.commit()
        return self.list_chat_history(user_id, norm_tab, limit=eff_max)

    def clear_chat_history(self, user_id: str, tab: str | None = None) -> int:
        with self._lock:
            if tab is not None:
                norm_tab = _normalize_chat_tab(tab)
                cur = self.conn.execute(
                    "DELETE FROM chat_messages WHERE user_id = ? AND tab = ?",
                    (user_id, norm_tab),
                )
            else:
                cur = self.conn.execute("DELETE FROM chat_messages WHERE user_id = ?", (user_id,))
            self.conn.commit()
            return cur.rowcount

    def close(self) -> None:
        with self._lock:
            try:
                self.conn.close()
            except Exception:
                pass


def _aggregate(rows: list) -> dict:
    agg: dict = defaultdict(lambda: {"total": 0.0, "count": 0})
    for r in rows:
        cat = r.get("category", "Other")
        agg[cat]["total"] += float(r.get("amount", 0))
        agg[cat]["count"] += 1
    return {k: v for k, v in agg.items()}
