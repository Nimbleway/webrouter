"""A fresh, empty ledger for every measurement, on SQLite (WAL) or PostgreSQL, closed and removed afterwards."""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

from tests.gateway.accounting import postgres
from tests.gateway.accounting.db import Db, Store, connect_postgres, connect_sqlite
from tests.gateway.accounting.schema import create_schema

Ledger = Callable[[], AbstractContextManager[Store]]
"""Opens a fresh ledger; ``store.connect()`` gives one more connection to it."""


@contextmanager
def _opened(dialect: str, opener: Callable[[], Db]) -> Iterator[Store]:
    store = Store(dialect, opener)
    try:
        create_schema(store.db)
        yield store
    finally:
        store.close()


@contextmanager
def sqlite_ledger() -> Iterator[Store]:
    with tempfile.TemporaryDirectory() as folder:
        path = str(Path(folder) / "ledger.sqlite3")
        with _opened("sqlite", lambda: connect_sqlite(path)) as store:
            yield store


def postgres_ledger(url: str) -> Ledger:
    """Fresh ledgers on the server at ``url``, each in its own schema, dropped afterwards."""

    @contextmanager
    def fresh() -> Iterator[Store]:
        with (
            postgres.scratch_schema(url, "holds") as schema,
            _opened("postgres", lambda: connect_postgres(url, schema)) as store,
        ):
            yield store

    return fresh
