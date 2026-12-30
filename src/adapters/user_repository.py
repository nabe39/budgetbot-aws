"""User repository for authentication and account management.
Supports PostgreSQL (Local/Production) and SQLite (Testing).
"""
import sqlite3
from pathlib import Path
from typing import Optional

from src.config import config
from src.adapters.pg_pool import borrow_postgres_conn


class UsernameTakenError(ValueError):
    """Raised when attempting to register a username that already exists."""


def _use_postgres() -> bool:
    return config.userstore_backend == "postgres"


def _postgres_conn():
    return borrow_postgres_conn(config.userstore_postgres_url)


def _get_sqlite_conn():
    db_path = config.userstore_sqlite_path
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, check_same_thread=False)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            username TEXT UNIQUE NOT NULL,
            full_name TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            email TEXT UNIQUE,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP,
            updated_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(users)").fetchall()}
    if "email" not in cols and "id" in cols:
        conn.execute("ALTER TABLE users ADD COLUMN email TEXT")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users(email)")
    if "is_active" not in cols and "id" in cols:
        conn.execute("ALTER TABLE users ADD COLUMN is_active INTEGER NOT NULL DEFAULT 1")
    conn.commit()
    return conn


def get_user_by_username(username: str) -> Optional[dict]:
    """Find user record by username."""
    if _use_postgres():
        with _postgres_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, username, full_name, password_hash, created_at, is_active FROM users WHERE username = %s;",
                    (username,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                return {
                    "id": row[0],
                    "user_id": row[0],
                    "PK": row[0],
                    "username": row[1],
                    "full_name": row[2],
                    "password_hash": row[3],
                    "created_at": str(row[4]),
                    "is_active": bool(row[5]) if row[5] is not None else True,
                }

    # SQLite fallback
    conn = _get_sqlite_conn()
    try:
        cur = conn.execute(
            "SELECT id, username, full_name, password_hash, created_at, is_active FROM users WHERE username = ?",
            (username,),
        )
        row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {
        "id": row[0],
        "user_id": row[0],
        "PK": row[0],
        "username": row[1],
        "full_name": row[2],
        "password_hash": row[3],
        "created_at": str(row[4]),
        "is_active": bool(row[5]) if row[5] is not None else True,
    }


def get_user_by_id(user_id: str) -> Optional[dict]:
    """Find user record by primary key id."""
    if _use_postgres():
        with _postgres_conn() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id, username, full_name, password_hash, created_at, is_active FROM users WHERE id = %s;",
                    (user_id,),
                )
                row = cur.fetchone()
                if not row:
                    return None
                return {
                    "id": row[0],
                    "user_id": row[0],
                    "PK": row[0],
                    "username": row[1],
                    "full_name": row[2],
                    "password_hash": row[3],
                    "created_at": str(row[4]),
                    "is_active": bool(row[5]) if row[5] is not None else True,
                }

    # SQLite fallback
    conn = _get_sqlite_conn()
    try:
        cur = conn.execute(
            "SELECT id, username, full_name, password_hash, created_at, is_active FROM users WHERE id = ?",
            (user_id,),
        )
        row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        return None
    return {
        "id": row[0],
        "user_id": row[0],
        "PK": row[0],
        "username": row[1],
        "full_name": row[2],
        "password_hash": row[3],
        "created_at": str(row[4]),
        "is_active": bool(row[5]) if row[5] is not None else True,
    }


def create_user(user_id: str, username: str, full_name: str, password_hash: str) -> dict:
    """Insert a new user record. Raises UsernameTakenError if username already exists."""
    if get_user_by_username(username):
        raise UsernameTakenError("Username already taken")

    if _use_postgres():
        import psycopg2

        try:
            with _postgres_conn() as conn:
                with conn.cursor() as cur:
                    cur.execute(
                        "INSERT INTO users (id, username, full_name, password_hash) VALUES (%s, %s, %s, %s);",
                        (user_id, username, full_name, password_hash),
                    )
        except psycopg2.IntegrityError as exc:
            raise UsernameTakenError("Username already taken") from exc
    else:
        conn = _get_sqlite_conn()
        try:
            conn.execute(
                "INSERT INTO users (id, username, full_name, password_hash) VALUES (?, ?, ?, ?)",
                (user_id, username, full_name, password_hash),
            )
            conn.commit()
        except sqlite3.IntegrityError as exc:
            raise UsernameTakenError("Username already taken") from exc
        finally:
            conn.close()

    return {"user_id": user_id, "username": username, "full_name": full_name}

