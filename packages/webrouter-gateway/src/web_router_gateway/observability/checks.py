"""Dependency checks the Gateway's own stores provide to :class:`~.readiness.Readiness`."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from sqlalchemy import Engine

from web_router_gateway.observability.readiness import Dependency
from web_router_gateway.storage.url import is_sqlite

DATABASE = "database"
# The query reads the schema page, so an unreadable or corrupt file fails rather than only a live socket passing.
SQLITE_QUERY = "SELECT count(*) FROM sqlite_master"
POSTGRES_QUERY = "SELECT 1"
SQLITE_CHECK_TIMEOUT_SECONDS = 0.25


def sql_dependency(engine: Engine) -> Dependency:
    """A read on the store. PostgreSQL is shared by every replica; an SQLite file is local.

    SQLite gets its own short-lived connection outside the pool, which never creates the file: a probe queued
    behind busy budget writers for a pooled connection would take a healthy single replica out of rotation,
    and a WAL reader never waits on a writer. PostgreSQL uses a raw pooled connection, so SQLAlchemy opens no
    transaction for it.
    """
    database = engine.url.database
    if is_sqlite(engine.url) and database and database != ":memory:":
        uri = Path(database).resolve().as_uri() + "?mode=rw"  # never creates the file
        return Dependency(DATABASE, lambda: _query(_sqlite(uri), SQLITE_QUERY), shared=False)
    shared = not is_sqlite(engine.url)
    return Dependency(DATABASE, lambda: _query(engine.raw_connection(), POSTGRES_QUERY), shared=shared)


def _sqlite(uri: str) -> sqlite3.Connection:
    return sqlite3.connect(uri, uri=True, timeout=SQLITE_CHECK_TIMEOUT_SECONDS, check_same_thread=False)


def _query(connection: Any, query: str) -> None:
    try:
        cursor = connection.cursor()
        try:
            cursor.execute(query)
            cursor.fetchone()
        finally:
            cursor.close()
    finally:
        connection.close()
