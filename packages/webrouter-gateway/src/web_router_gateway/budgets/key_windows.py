"""Open a virtual key's current budget windows: what a paid call on that key reserves against.

The data path calls this, so it sits beside the budget code and not in the admin package.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Connection, RowMapping, select

from web_router_gateway.budgets.periods import period_end
from web_router_gateway.budgets.windows import current_window, open_window
from web_router_gateway.budgets.zones import budget_timezone
from web_router_gateway.storage.models import key_budgets
from web_router_gateway.storage.models.key_budgets import budget_id


def open_windows(
    connection: Connection, kid: str, *, timezone: str | None = None, now: datetime | None = None
) -> list[int]:
    """The ids of the key's current windows, opened at each budget's limit if new: what a reservation draws on.

    ``connection`` must have no transaction open. The budget rows stay locked until the windows are open, so
    a concurrent change to them waits and then applies to those windows instead of being missed, and two calls
    that disagree on the time zone, one of them having read it before a change, still open one window.
    """
    moment = now or datetime.now(UTC)
    query = select(key_budgets).where(key_budgets.c.kid == kid).order_by(key_budgets.c.period).with_for_update()
    with connection.begin():
        rows = connection.execute(query).mappings().all()
        zone = budget_timezone(connection, timezone)
        return [_open(connection, row, moment, zone) for row in rows]


def _open(connection: Connection, row: RowMapping, moment: datetime, zone: str) -> int:
    period, budget = row["period"], budget_id(row["kid"], row["period"])
    start, window = current_window(connection, budget, period, moment, zone)
    if window is not None:
        return int(window["id"])
    limit, ends_at = int(row["limit_micros"]), period_end(period, start, zone)
    return open_window(connection, budget, start, limit, hard=bool(row["hard"]), ends_at=ends_at)
