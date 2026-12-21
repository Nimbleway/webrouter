"""The prototype's tables: windows, holds, the windows each hold covers, events and outbox.

Money is integer micro-dollars (``BIGINT``) everywhere. The ``CHECK`` and
``UNIQUE`` constraints are a backstop under the ledger's own logic: a window can
never go negative, and a reservation can post each kind of spend event once.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from tests.gateway.accounting.db import Db, Store

MICROS = Decimal(1_000_000)

_TABLES = (
    """CREATE TABLE budget_windows (
        id {serial},
        budget_id TEXT NOT NULL,
        period_start TEXT NOT NULL,
        limit_micros BIGINT NOT NULL,
        hard INTEGER NOT NULL,
        spent BIGINT NOT NULL DEFAULT 0 CHECK (spent >= 0),
        reserved BIGINT NOT NULL DEFAULT 0 CHECK (reserved >= 0),
        overage BIGINT NOT NULL DEFAULT 0 CHECK (overage >= 0),
        UNIQUE (budget_id, period_start)
    )""",
    """CREATE TABLE reservations (
        id TEXT PRIMARY KEY,
        amount BIGINT NOT NULL CHECK (amount > 0),
        actual BIGINT,
        state TEXT NOT NULL CHECK (state IN ('held', 'settled', 'released')),
        lease_until BIGINT NOT NULL,
        assumed INTEGER NOT NULL DEFAULT 0,
        verified INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE reservation_windows (
        reservation_id TEXT NOT NULL REFERENCES reservations (id),
        window_id BIGINT NOT NULL REFERENCES budget_windows (id),
        PRIMARY KEY (reservation_id, window_id)
    )""",
    """CREATE TABLE spend_events (
        id {serial},
        reservation_id TEXT NOT NULL REFERENCES reservations (id),
        kind TEXT NOT NULL,
        amount BIGINT NOT NULL,
        UNIQUE (reservation_id, kind)
    )""",
    """CREATE TABLE outbox (
        id {serial},
        reservation_id TEXT NOT NULL REFERENCES reservations (id),
        kind TEXT NOT NULL
    )""",
)


def create_schema(db: Db) -> None:
    serial = "INTEGER PRIMARY KEY" if db.dialect == "sqlite" else "BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY"
    with db.transaction():
        for table in _TABLES:
            db.execute(table.format(serial=serial))


@contextmanager
def fresh_store(dialect: str, opener: Callable[[], Db]) -> Iterator[Store]:
    """A :class:`Store` on an empty ledger with the tables made; every connection it opened closed on the way out."""
    store = Store(dialect, opener)
    try:
        create_schema(store.db)
        yield store
    finally:
        store.close()


def ensure_window(db: Db, budget_id: str, period_start: str, limit_micros: int, *, hard: bool = True) -> int:
    """Create the window on first use (so no reset job exists) and return its id."""
    with db.transaction():
        db.execute(
            "INSERT INTO budget_windows (budget_id, period_start, limit_micros, hard) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (budget_id, period_start) DO NOTHING",
            (budget_id, period_start, limit_micros, int(hard)),
        )
        (row,) = db.execute(
            "SELECT id FROM budget_windows WHERE budget_id = ? AND period_start = ?", (budget_id, period_start)
        ).fetchall()
    return int(row[0])


def estimate_micros(dollars: Decimal) -> int:
    """Estimates round up, so a hold never falls short of a known price."""
    return int((dollars * MICROS).to_integral_value(rounding=ROUND_CEILING))


def settled_micros(dollars: Decimal) -> int:
    """Settlements round to the nearest micro-dollar."""
    return int((dollars * MICROS).to_integral_value(rounding=ROUND_HALF_UP))
