"""Migrate an empty database to the Gateway's schema, with its event store as the spend sink.

The ledger hands each posting to a spend sink inside its own transaction. Here that sink is the
Gateway's own event store, which writes a spend event and an outbox row, so the audit can prove
each posting is recorded exactly once and rolls back with the money.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine

from tests.gateway.accounting.db import Db, Dialect, Store
from web_router_gateway.budgets import estimate_micros, settled_micros
from web_router_gateway.budgets.windows import open_window
from web_router_gateway.storage import migrate
from web_router_gateway.storage.events import record

__all__ = ["create_schema", "ensure_window", "estimate_micros", "fresh_store", "record", "settled_micros"]


def create_schema(engine: Engine) -> None:
    """Run the Gateway's migrations."""
    migrate.upgrade(engine)


@contextmanager
def fresh_store(dialect: Dialect, engine: Engine) -> Iterator[Store]:
    """A :class:`Store` on ``engine``, migrated; its connections closed and the engine disposed on the way out."""
    try:
        create_schema(engine)
        store = Store(dialect, engine)
    except BaseException:
        engine.dispose()
        raise
    try:
        yield store
    finally:
        store.close()


def ensure_window(db: Db, budget_id: str, period_start: str, limit_micros: int, *, hard: bool = True) -> int:
    with db.connection.begin():
        return open_window(db.connection, budget_id, period_start, limit_micros, hard=hard, ends_at=None)
