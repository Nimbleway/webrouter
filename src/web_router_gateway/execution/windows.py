"""The budget windows one call is held in: its key's soft ledger window, and each hard budget of its team.

A window is opened on first use for the period that contains ``now`` in ``budgets.timezone``: a day, a week
starting on Monday, or a calendar month. The key's ledger window is daily and never refuses; it exists so every
call, budgeted or not, has a reservation for its spend events to belong to.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import Connection

from web_router_gateway.auth import Principal
from web_router_gateway.budgets import ensure_window, estimate_micros
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.execution.constants import KEY_LEDGER, LEDGER_LIMIT_MICROS, TEAM_BUDGET

DAY, WEEK, MONTH = "day", "week", "month"


MSG_NAIVE = "the moment needs a timezone"


# The admin API's budgets/periods.py computes the same text; when the two branches meet, keep one of them.
def period_start(period: str, now: datetime, timezone: str) -> str:
    """The first instant of the ``period`` that holds ``now`` in ``timezone``, as ISO 8601 text with its offset.

    This text is half of a budget window's key, so it must match what the admin API writes, character for character.
    """
    if now.tzinfo is None:
        raise ValueError(MSG_NAIVE)
    start = now.astimezone(ZoneInfo(timezone)).replace(hour=0, minute=0, second=0, microsecond=0)
    if period == WEEK:
        start -= timedelta(days=start.weekday())
    elif period == MONTH:
        start = start.replace(day=1)
    elif period != DAY:
        raise ValueError(f"unknown period {period!r}")
    # ZoneInfo takes the offset from the wall-clock time, so a DST change since the start is honoured.
    return start.isoformat()


def windows_for(connection: Connection, config: GatewayConfig, principal: Principal, now: datetime) -> list[int]:
    """Open (on first use) and return the ids of every window a call by ``principal`` is held in."""
    zone = config.budgets.timezone
    ledger = KEY_LEDGER.format(kid=principal.kid)
    found = [ensure_window(connection, ledger, period_start(DAY, now, zone), LEDGER_LIMIT_MICROS, hard=False)]
    team = next((one for one in config.teams if one.id == principal.team), None)
    if team is None:
        return found
    for budget in team.budgets:
        budget_id = TEAM_BUDGET.format(team=team.id, period=budget.period)
        limit = estimate_micros(Decimal(str(budget.limit_usd)))
        found.append(ensure_window(connection, budget_id, period_start(budget.period, now, zone), limit, hard=True))
    return found
