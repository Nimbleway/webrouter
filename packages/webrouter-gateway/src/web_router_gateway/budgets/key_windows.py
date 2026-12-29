"""Open a virtual key's current budget windows: what a paid call on that key reserves against.

The data path calls this, so it sits beside the budget code and not in the admin package.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import Connection, select

from web_router_gateway.budgets.windows import use_window
from web_router_gateway.budgets.zones import budget_timezone
from web_router_gateway.storage.models import key_budgets
from web_router_gateway.storage.models.key_budgets import budget_id


def open_windows(
    connection: Connection, kid: str, *, timezone: str | None = None, now: datetime | None = None
) -> list[int]:
    """The ids of the key's current windows, opened at each budget's limit if new: what a reservation draws on.

    ``connection`` must have no transaction open. The budget rows stay locked until the windows are open, so
    a concurrent change to them waits and then applies to those windows instead of being missed.
    """
    moment = now or datetime.now(UTC)
    query = select(key_budgets).where(key_budgets.c.kid == kid).with_for_update(read=True)
    with connection.begin():
        rows = connection.execute(query).mappings().all()
        zone = budget_timezone(connection, timezone)
        return [
            use_window(
                connection,
                budget_id(kid, row["period"]),
                row["period"],
                int(row["limit_micros"]),
                hard=bool(row["hard"]),
                now=moment,
                zone=zone,
            )
            for row in rows
        ]
