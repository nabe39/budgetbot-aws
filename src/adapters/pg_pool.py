"""Shared thread-safe PostgreSQL connection pool for lightweight adapters."""
from contextlib import contextmanager
import threading
from typing import Iterator

_POOL_LOCK = threading.Lock()
_POOLS: dict[str, object] = {}


def _get_pool(dsn: str, minconn: int = 1, maxconn: int = 10):
    if not dsn:
        raise ValueError("USERSTORE_POSTGRES_URL must be set for Postgres backend")
    with _POOL_LOCK:
        pool = _POOLS.get(dsn)
        if pool is None:
            from psycopg2 import pool as pg_pool

            pool = pg_pool.ThreadedConnectionPool(minconn=minconn, maxconn=maxconn, dsn=dsn)
            _POOLS[dsn] = pool
        return pool


@contextmanager
def borrow_postgres_conn(dsn: str, minconn: int = 1, maxconn: int = 10) -> Iterator:
    """Borrow a healthy autocommit psycopg2 connection from the shared per-DSN pool."""
    import psycopg2

    pool = _get_pool(dsn, minconn=minconn, maxconn=maxconn)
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
    except (psycopg2.OperationalError, psycopg2.InterfaceError):
        broken = True
        raise
    finally:
        try:
            pool.putconn(conn, close=broken or conn.closed != 0)
        except Exception:
            pass


def close_all_pools() -> None:
    """Close and clear all pooled PostgreSQL connections."""
    with _POOL_LOCK:
        for pool in _POOLS.values():
            try:
                pool.closeall()
            except Exception:
                pass
        _POOLS.clear()
