"""Read daily usage, limited to the team of whoever is asking."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import Connection, and_, func, select

from web_router_gateway.auth import Principal
from web_router_gateway.storage.models import usage_daily, virtual_key

MSG_NO_TEAM = "usage is read with a key that belongs to a team"


@dataclass(frozen=True)
class DailyUsage:
    """One UTC day's charges by one owner, provider, method and outcome; ``None`` is a value nobody recorded."""

    day: date
    owner: str | None
    provider: str | None
    """The backend that answered or, when none did, the one tried; ``None`` if the charge covers several."""
    method: str | None
    outcome: str | None
    charges: int
    """One per hold charged, so a call that fell back to another backend adds one for each."""
    spent_micros: int
    """The settled amounts; it leaves out ``assumed_charges``."""
    assumed_charges: int
    """Charges whose real amount is unknown, because they were never settled."""
    assumed_micros: int
    """What the budget was charged for them: their estimates, not a reported cost."""


def team_usage(connection: Connection, caller: Principal, first: date, last: date) -> list[DailyUsage]:
    """The caller's team's usage from ``first`` to ``last``, both included, oldest day first.

    The team comes from the authenticated key alone. ``connection`` must have no transaction open.
    """
    if not caller.team:  # an admin key has no team, and usage nobody could attribute is stored without one
        raise ValueError(MSG_NO_TEAM)
    return usage_of(connection, caller.team, first, last)


def usage_of(connection: Connection, team_id: str, first: date, last: date) -> list[DailyUsage]:
    """:func:`team_usage` for an operator on the host, who may name any team; never pass a caller's input."""
    daily = usage_daily.c
    groups = (daily.day, virtual_key.c.owner, daily.provider, daily.method, daily.outcome)
    totals = (daily.charges, daily.spent_micros, daily.assumed_charges, daily.assumed_micros)
    its_key = and_(virtual_key.c.kid == daily.key_id, virtual_key.c.team == daily.team_id)
    query = (
        select(*groups, *(func.sum(total).label(total.name) for total in totals))
        .select_from(usage_daily.outerjoin(virtual_key, its_key))
        .where(daily.team_id == team_id, daily.day.between(first, last))
        .group_by(*groups)
        .having(func.sum(daily.charges) != 0)  # a correction can move a bucket's only charge to another one
        .order_by(*groups)
    )
    with connection.begin():
        rows = connection.execute(query).all()
    return [
        DailyUsage(
            day=row.day,
            owner=row.owner,
            provider=row.provider or None,
            method=row.method or None,
            outcome=row.outcome or None,
            charges=int(row.charges),
            spent_micros=int(row.spent_micros),
            assumed_charges=int(row.assumed_charges),
            assumed_micros=int(row.assumed_micros),
        )
        for row in rows
    ]
