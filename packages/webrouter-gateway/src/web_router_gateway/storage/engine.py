"""SQLAlchemy engines for the two stores.

SQLite runs in WAL mode with foreign keys on. Python's sqlite3 module would otherwise open
transactions on its own schedule, so the driver's autocommit is switched off and every SQLAlchemy
transaction starts with ``BEGIN IMMEDIATE``: it takes the write lock up front, the way the budget
ledger needs, and DDL runs inside the transaction, so a failed migration leaves nothing behind.

PostgreSQL runs at read committed whatever the server's default: a transaction that waited for a lock
must see what the transaction it waited for committed.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pg8000
from sqlalchemy import Connection, Engine, create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

from web_router_gateway.storage.errors import GatewayStoreError
from web_router_gateway.storage.tls import postgres_connect_args
from web_router_gateway.storage.url import is_sqlite

BUSY_TIMEOUT_MS = 30_000
_PG8000_OPTIONS = frozenset(inspect.signature(pg8000.connect).parameters)
MSG_BAD_OPTION = "database.url sets an option the database driver cannot use; check the URL's query string"
MSG_NO_WAL = "SQLite refused WAL mode (it reports {mode!r}): keep the database on a local file system"


def create_store_engine(url: URL) -> Engine:
    """An engine for ``url``; the caller disposes of it. A bad query option is refused without echoing it."""
    if not is_sqlite(url):
        url, connect_args = postgres_connect_args(url)
        if set(url.query) - _PG8000_OPTIONS:  # pg8000 would raise TypeError only at the first connect
            raise GatewayStoreError(MSG_BAD_OPTION)
        return create_engine(url, pool_pre_ping=True, connect_args=connect_args, isolation_level="READ COMMITTED")
    _check_sqlite_options(url)
    engine = create_engine(url, connect_args={"timeout": BUSY_TIMEOUT_MS / 1000})
    event.listen(engine, "connect", sqlite_connect)
    event.listen(engine, "begin", _sqlite_begin)
    return engine


@contextmanager
def transaction(bind: Engine | Connection) -> Iterator[Connection]:
    """A new transaction on an engine, or the caller's own, which the caller then commits."""
    if isinstance(bind, Connection):
        yield bind
    else:
        with bind.begin() as connection:
            yield connection


def create_check_engine(url: URL, timeout: float) -> Engine:
    """A PostgreSQL engine for health checks: every connection is new and closed after use, outside the
    store's pool, and its socket gives up after ``timeout`` seconds. ``sslmode`` applies as in the store."""
    url, connect_args = postgres_connect_args(url)
    return create_engine(url, poolclass=NullPool, connect_args={**connect_args, "timeout": timeout})


def _check_sqlite_options(url: URL) -> None:
    """Parse the query options the way the engine will, so a value it cannot use is refused cleanly."""
    try:
        url.get_dialect()().create_connect_args(url)
    except (TypeError, ValueError):
        raise GatewayStoreError(MSG_BAD_OPTION) from None


def sqlite_connect(dbapi_connection: Any, _record: Any) -> None:
    """Set each new SQLite connection up; refuse one that cannot run in WAL mode."""
    dbapi_connection.isolation_level = None  # SQLAlchemy, not the driver, opens transactions
    cursor = dbapi_connection.cursor()
    try:
        (mode,) = cursor.execute("PRAGMA journal_mode=WAL").fetchone()
        if str(mode).lower() != "wal":
            raise GatewayStoreError(MSG_NO_WAL.format(mode=mode))
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
    finally:
        cursor.close()


def _sqlite_begin(connection: Any) -> None:
    connection.exec_driver_sql("BEGIN IMMEDIATE")
