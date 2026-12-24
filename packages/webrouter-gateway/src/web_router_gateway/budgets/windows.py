"""Budget windows: opened on first use, locked in a stable order, and checked against a hold."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Connection, func, select
from sqlalchemy.dialects import postgresql, sqlite

from web_router_gateway.budgets.outcomes import Outcome
from web_router_gateway.storage.models import budget_reservation_windows as links
from web_router_gateway.storage.models import budget_reservations as holds
from web_router_gateway.storage.models import budget_windows as windows
from web_router_gateway.storage.models.budgets import HELD

MSG_NO_WINDOWS = "a reservation needs at least one budget window"
MSG_UNKNOWN_WINDOW = "unknown window among {ids}"
_KEY = ["budget_id", "period_start"]
_FIELDS = ("id", "limit_micros", "hard", "spent_micros", "reserved_micros", "overage_micros")
_COLUMNS = [windows.c[name] for name in _FIELDS]


@dataclass(frozen=True)
class Window:
    id: int
    limit: int
    hard: bool
    spent: int
    reserved: int
    overage: int


def ensure_window(connection: Connection, budget_id: str, period_start: str, limit_micros: int, *, hard: bool) -> int:
    """Open the window for this budget and period on first use (so no reset job exists) and return its id.

    A window that already exists keeps the limit it opened with.
    """
    with connection.begin():
        return open_window(connection, budget_id, period_start, limit_micros, hard=hard)


def open_window(connection: Connection, budget_id: str, period_start: str, limit_micros: int, *, hard: bool) -> int:
    """:func:`ensure_window` inside the caller's open transaction."""
    values = {"budget_id": budget_id, "period_start": period_start, "limit_micros": limit_micros, "hard": hard}
    dialect = postgresql if connection.dialect.name == "postgresql" else sqlite
    connection.execute(dialect.insert(windows).values(**values).on_conflict_do_nothing(index_elements=_KEY))
    found = select(windows.c.id).where(windows.c.budget_id == budget_id, windows.c.period_start == period_start)
    return int(connection.execute(found).scalar_one())


def lock_windows(connection: Connection, window_ids: Sequence[int]) -> list[Window]:
    """Lock the windows in ascending id order and return them; an unknown id is an error.

    PostgreSQL locks each row; on SQLite the transaction already holds the database write lock.
    """
    ids = sorted(set(window_ids))
    if not ids:
        raise ValueError(MSG_NO_WINDOWS)
    query = select(*_COLUMNS).where(windows.c.id.in_(ids)).order_by(windows.c.id).with_for_update()
    found = [_window(row) for row in connection.execute(query)]
    if len(found) != len(ids):
        raise ValueError(MSG_UNKNOWN_WINDOW.format(ids=ids))
    return found


def read_window(connection: Connection, budget_id: str, period_start: str) -> Window | None:
    """The window for this budget and period as it stands, unlocked, or ``None`` before a call opens it."""
    where = (windows.c.budget_id == budget_id, windows.c.period_start == period_start)
    row = connection.execute(select(*_COLUMNS).where(*where)).first()
    return None if row is None else _window(row)


def _window(row: Sequence[Any]) -> Window:
    return Window(int(row[0]), int(row[1]), bool(row[2]), int(row[3]), int(row[4]), int(row[5]))


def classify(found: Sequence[Window], amount: int) -> Outcome:
    """A permanent shortfall in any hard window wins over a temporary one; soft windows never block."""
    hard = [w for w in found if w.hard]
    if any(w.spent + amount > w.limit for w in hard):
        return Outcome.BUDGET_EXCEEDED
    if any(w.spent + w.reserved + amount > w.limit for w in hard):
        return Outcome.TEMPORARILY_RESERVED
    return Outcome.ADMITTED


def blocking_ids(found: Sequence[Window], amount: int) -> list[int]:
    """The hard windows whose outstanding holds keep ``amount`` out."""
    return [w.id for w in found if w.hard and w.spent + w.reserved + amount > w.limit]


def earliest_expiry(connection: Connection, window_ids: Sequence[int]) -> int | None:
    """When the first hold still open in these windows expires, or ``None`` when none is open."""
    query = (
        select(func.min(holds.c.expires_at))
        .select_from(holds.join(links, links.c.reservation_id == holds.c.id))
        .where(links.c.window_id.in_(window_ids), holds.c.state == HELD)
    )
    found = connection.execute(query).scalar_one()
    return None if found is None else int(found)
