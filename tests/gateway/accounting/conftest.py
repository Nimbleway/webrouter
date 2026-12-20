"""Run every accounting test once on SQLite (WAL) and once on PostgreSQL.

Each test gets an empty ledger: a fresh SQLite file, or its own PostgreSQL
schema dropped afterwards. ``store.connect()`` opens another connection to the
same ledger, one per concurrent worker.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.gateway.accounting import postgres
from tests.gateway.accounting.db import Store, connect_postgres, connect_sqlite
from tests.gateway.accounting.schema import create_schema


@pytest.fixture(scope="session")
def postgres_url() -> Iterator[str]:
    try:
        with postgres.server() as url:
            yield url
    except postgres.Unavailable as reason:
        pytest.skip(f"PostgreSQL accounting tests skipped: {reason}")


def _sqlite_store(tmp_path: Path) -> Iterator[Store]:
    path = str(tmp_path / "ledger.sqlite3")
    store = Store("sqlite", lambda: connect_sqlite(path))
    try:
        create_schema(store.db)
        yield store
    finally:
        store.close()


def _postgres_store(url: str) -> Iterator[Store]:
    with postgres.scratch_schema(url, "accounting") as schema:
        store = Store("postgres", lambda: connect_postgres(url, schema))
        try:
            create_schema(store.db)
            yield store
        finally:
            store.close()


@pytest.fixture(params=["sqlite", "postgres"])
def store(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Store]:
    if request.param == "sqlite":
        yield from _sqlite_store(tmp_path)
    else:
        yield from _postgres_store(request.getfixturevalue("postgres_url"))
