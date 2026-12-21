"""Migrate an empty database to the Gateway's schema, and stand in for the event store beside it.

The ledger hands each posting to a spend sink inside its own transaction. Here the sink writes a
spend event and an outbox row to two test tables, so the audit can prove each posting is recorded
exactly once and rolls back with the money.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, text

from tests.gateway.accounting.db import Db, Dialect, Store
from web_router_gateway.budgets import SpendEvent, estimate_micros, settled_micros
from web_router_gateway.budgets import ensure_window as _ensure_window
from web_router_gateway.storage import migrate

__all__ = ["create_schema", "ensure_window", "estimate_micros", "fresh_store", "record", "settled_micros"]

_TABLES = (
    """CREATE TABLE spend_events (
        id {serial},
        reservation_id VARCHAR(128) NOT NULL REFERENCES budget_reservations (id),
        kind TEXT NOT NULL,
        amount BIGINT NOT NULL,
        UNIQUE (reservation_id, kind)
    )""",
    """CREATE TABLE outbox (
        id {serial},
        reservation_id VARCHAR(128) NOT NULL REFERENCES budget_reservations (id),
        kind TEXT NOT NULL
    )""",
)


def create_schema(engine: Engine) -> None:
    """Run the Gateway's migrations, then add the stand-in event tables."""
    migrate.upgrade(engine)
    serial = (
        "INTEGER PRIMARY KEY" if engine.dialect.name == "sqlite" else "BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY"
    )
    with engine.begin() as connection:
        for table in _TABLES:
            connection.exec_driver_sql(table.format(serial=serial))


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


def record(connection: Connection, posting: SpendEvent) -> None:
    """The spend sink: one event and one outbox row, in the settling transaction."""
    values = {"rid": posting.reservation_id, "kind": posting.kind.value, "amount": posting.amount_micros}
    connection.execute(
        text("INSERT INTO spend_events (reservation_id, kind, amount) VALUES (:rid, :kind, :amount)"), values
    )
    connection.execute(text("INSERT INTO outbox (reservation_id, kind) VALUES (:rid, :kind)"), values)


def ensure_window(db: Db, budget_id: str, period_start: str, limit_micros: int, *, hard: bool = True) -> int:
    return _ensure_window(db.connection, budget_id, period_start, limit_micros, hard=hard)
