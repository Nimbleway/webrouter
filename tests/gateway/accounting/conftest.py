"""Run every accounting test once on SQLite (WAL) and once on PostgreSQL.

Each test gets an empty ledger migrated to the Gateway's schema: a fresh SQLite
file, or its own PostgreSQL database dropped afterwards. ``store.connect()`` opens another connection to the
same ledger, one per concurrent worker.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.gateway.accounting.db import Store, sqlite_engine
from tests.gateway.accounting.schema import fresh_store
from tests.gateway.postgres import engine as postgres_engine
from tests.gateway.postgres import scratch_database


def _sqlite_store(tmp_path: Path) -> Iterator[Store]:
    with fresh_store("sqlite", sqlite_engine(str(tmp_path / "ledger.sqlite3"))) as store:
        yield store


def _postgres_store(url: str) -> Iterator[Store]:
    with scratch_database(url, "accounting") as database, fresh_store("postgres", postgres_engine(database)) as store:
        yield store


@pytest.fixture(params=["sqlite", "postgres"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Store]:
    if request.param == "sqlite":
        yield from _sqlite_store(tmp_path)
    else:
        yield from _postgres_store(request.getfixturevalue("postgres_url"))
