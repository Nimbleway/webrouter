"""Every SQLite connection runs in WAL mode, or the store refuses to open."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from sqlalchemy import text

from tests.gateway.storage.conftest import sqlite_target
from web_router_gateway.storage import GatewayStoreError, open_store
from web_router_gateway.storage.engine import sqlite_connect


def test_an_opened_store_runs_in_wal_mode(tmp_path: Path) -> None:
    with open_store(sqlite_target(tmp_path).config, migrate_schema=True) as store, store.engine.connect() as connection:
        assert connection.execute(text("PRAGMA journal_mode")).scalar_one() == "wal"


def test_a_connection_that_refuses_wal_is_refused() -> None:
    connection = sqlite3.connect(":memory:")  # SQLite keeps an in-memory database's journal in memory
    try:
        with pytest.raises(GatewayStoreError, match="refused WAL mode \\(it reports 'memory'\\)"):
            sqlite_connect(connection, None)
    finally:
        connection.close()
