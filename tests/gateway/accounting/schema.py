"""Migrate an empty database to the Gateway's schema, with its event store as the spend sink.

The ledger hands each posting to a spend sink inside its own transaction. Here that sink is the
Gateway's own event store, which writes a spend event and an outbox row, so the audit can prove
each posting is recorded exactly once and rolls back with the money.
"""

from __future__ import annotations

from sqlalchemy import Engine

from tests.gateway.accounting.db import Db
from web_router_gateway.budgets import ensure_window as _ensure_window
from web_router_gateway.budgets import estimate_micros, settled_micros
from web_router_gateway.storage import migrate
from web_router_gateway.storage.events import record

__all__ = ["create_schema", "ensure_window", "estimate_micros", "record", "settled_micros"]


def create_schema(engine: Engine) -> None:
    """Run the Gateway's migrations."""
    migrate.upgrade(engine)


def ensure_window(db: Db, budget_id: str, period_start: str, limit_micros: int, *, hard: bool = True) -> int:
    return _ensure_window(db.connection, budget_id, period_start, limit_micros, hard=hard)
