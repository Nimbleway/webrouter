"""Dependency checks the Gateway's own stores provide to :class:`~.readiness.Readiness`."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from sqlalchemy import Engine
from sqlalchemy.engine import URL

from web_router_gateway.observability.constants import CHECK_TIMEOUT_SECONDS
from web_router_gateway.observability.readiness import Dependency
from web_router_gateway.storage.engine import create_check_engine
from web_router_gateway.storage.url import is_sqlite

DATABASE = "database"
# The query reads the schema page, so an unreadable or corrupt file fails rather than only a live socket passing.
SQLITE_QUERY = "SELECT count(*) FROM sqlite_master"
POSTGRES_QUERY = "SELECT 1"
SQLITE_CHECK_TIMEOUT_SECONDS = 0.25
# Under the check limit, so a check stuck on a dead connection ends and the next one opens a new one.
POSTGRES_SOCKET_TIMEOUT_SECONDS = CHECK_TIMEOUT_SECONDS * 0.8


def sql_dependency(engine: Engine, url: URL) -> Dependency:
    """A read on the store at ``url``. PostgreSQL is shared by every replica; an SQLite file is local.

    Each check opens its own short-lived connection outside the store's pool: a probe queued behind busy
    requests for a pooled connection would report a healthy database as down. The SQLite one never creates
    the file, and a WAL reader never waits on a writer. The PostgreSQL one has a socket timeout under the
    check limit, so a dead connection fails its check and the next check connects anew. It is built from
    ``url``, the store's own, so its ``sslmode`` applies.
    """
    database = engine.url.database
    if is_sqlite(engine.url) and database and database != ":memory:":
        uri = Path(database).resolve().as_uri() + "?mode=rw"  # never creates the file
        return Dependency(DATABASE, lambda: _query(_sqlite(uri), SQLITE_QUERY), shared=False)
    if is_sqlite(engine.url):  # in memory: only this process can reach it
        return Dependency(DATABASE, lambda: _query(engine.raw_connection(), POSTGRES_QUERY), shared=False)
    probe = create_check_engine(url, POSTGRES_SOCKET_TIMEOUT_SECONDS)
    return Dependency(DATABASE, lambda: _query(probe.raw_connection(), POSTGRES_QUERY), shared=True)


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
