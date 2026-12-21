"""A fresh, empty ledger for every measurement, on SQLite (WAL) or PostgreSQL, closed and removed afterwards."""

from __future__ import annotations

import tempfile
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

from tests.gateway.accounting.db import Store, sqlite_engine
from tests.gateway.accounting.schema import fresh_store
from tests.gateway.postgres import engine, scratch_database

Ledger = Callable[[], AbstractContextManager[Store]]
"""Opens a fresh ledger; ``store.connect()`` gives one more connection to it."""


@contextmanager
def sqlite_ledger() -> Iterator[Store]:
    with (
        tempfile.TemporaryDirectory() as folder,
        fresh_store("sqlite", sqlite_engine(str(Path(folder) / "ledger.sqlite3"))) as store,
    ):
        yield store


def postgres_ledger(url: str) -> Ledger:
    """Fresh ledgers on the server at ``url``, each in its own database, dropped afterwards."""

    @contextmanager
    def fresh() -> Iterator[Store]:
        with scratch_database(url, "holds") as database, fresh_store("postgres", engine(database)) as store:
            yield store

    return fresh
