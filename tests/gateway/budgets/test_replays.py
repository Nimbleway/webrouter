"""A replay that races its original over other windows, and undoing the budget migration."""

from __future__ import annotations

import threading

import pytest
from alembic import command
from sqlalchemy import inspect

from tests.gateway.accounting.concurrency import contend
from tests.gateway.accounting.db import Db, Store
from tests.gateway.accounting.schema import ensure_window
from web_router_gateway import budgets
from web_router_gateway.budgets import Outcome
from web_router_gateway.storage.migrate import alembic_config


def test_a_replay_racing_its_original_over_other_windows_is_a_replay(store: Store) -> None:
    if store.dialect == "sqlite":
        pytest.skip("SQLite runs one writer at a time, so two reservations never pass the replay check together")
    first, second = ensure_window(store.db, "first", "day", 100), ensure_window(store.db, "second", "day", 100)
    both_locked = threading.Barrier(2, timeout=10)

    def attempt(db: Db, index: int) -> Outcome:
        windows = [first] if index == 0 else [second]
        return budgets.reserve(db.connection, "r", windows, 40, expires_at=10**12, hook=_at_lock(both_locked)).outcome

    assert sorted(o.value for o in contend(store.connect, 2, attempt)) == ["admitted", "replayed"]
    held = store.db.rows("SELECT reserved_micros FROM budget_windows ORDER BY id")
    assert sorted(int(row[0]) for row in held) == [0, 40]


def _at_lock(barrier: threading.Barrier) -> budgets.outcomes.Checkpoint:
    def wait(point: str) -> None:
        if point == "after_lock":
            barrier.wait()

    return wait


def test_undoing_the_budget_migration_stamps_the_schema_back(store: Store) -> None:
    store.db.close()
    with store.engine.begin() as connection:
        connection.exec_driver_sql("DROP TABLE outbox")  # the test event tables point at the budget tables
        connection.exec_driver_sql("DROP TABLE spend_events")
        command.downgrade(alembic_config(connection), "0001")
    with store.engine.connect() as connection:
        version = connection.exec_driver_sql("SELECT schema_version FROM meta").scalar_one()
        left = {name for name in inspect(connection).get_table_names() if name.startswith("budget_")}
    assert (version, left) == (1, set())
