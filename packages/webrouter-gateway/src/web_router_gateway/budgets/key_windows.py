"""Open a virtual key's current budget windows, its own and its maker's: what a paid call on that key reserves against.

The data path calls this, so it sits beside the budget code and not in the admin package.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, Select, select

from web_router_gateway.budgets.periods import period_start
from web_router_gateway.budgets.windows import Window, open_window, read_window
from web_router_gateway.storage.models import key_budgets, member_key
from web_router_gateway.storage.models.key_budgets import budget_id
from web_router_gateway.storage.models.members import member_budget_id


def open_windows(connection: Connection, kid: str, *, timezone: str = "UTC", now: datetime | None = None) -> list[int]:
    """The ids of the key's current windows, opened at each budget's limit if new: what a reservation draws on.

    ``connection`` must have no transaction open. The budget rows stay locked until the windows are open, so
    a concurrent change to them waits and then applies to those windows instead of being missed.
    """
    moment = now or datetime.now(UTC)
    query = select(key_budgets).where(key_budgets.c.kid == kid).with_for_update(read=True)
    with connection.begin():
        rows = connection.execute(query).mappings().all()
        return [
            open_window(
                connection,
                budget_id(kid, row["period"]),
                period_start(row["period"], moment, timezone),
                int(row["limit_micros"]),
                hard=bool(row["hard"]),
            )
            for row in rows
        ]


def open_member_window(connection: Connection, team: str, member: str, *, timezone: str, now: datetime) -> int:
    """The current window of the budget all keys ``member`` made in ``team`` share, opened at its limit if new.

    The budget outlives its credential: a revoked or expired one still limits the keys made with it. Its row stays
    locked until the window is open, as in :func:`open_windows`.
    """
    query = _member_budget(team, member).with_for_update(read=True)
    with connection.begin():
        row = connection.execute(query).one()
        start = period_start(row.period, now, timezone)
        budget = member_budget_id(team, member, row.period)
        return open_window(connection, budget, start, int(row.limit_micros), hard=True)


def read_member_window(
    connection: Connection, team: str, member: str, *, timezone: str, now: datetime
) -> Window | None:
    """The window :func:`open_member_window` would return, as it stands, or ``None`` before a call opens it."""
    period = connection.execute(_member_budget(team, member)).one().period
    return read_window(connection, member_budget_id(team, member, period), period_start(period, now, timezone))


def _member_budget(team: str, member: str) -> Select[Any]:
    query = select(member_key.c.period, member_key.c.limit_micros)
    return query.where(member_key.c.team == team, member_key.c.member == member)
