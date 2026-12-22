"""The budget windows one call is held in: its key's soft ledger window, each hard budget of its team, and each
budget set on the key itself.

A window is opened on first use for the period that contains ``now`` in ``budgets.timezone``: a day, a week
starting on Monday, or a calendar month. The key's ledger window is daily and never refuses; it exists so every
call, budgeted or not, has a reservation for its spend events to belong to.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import Connection

from web_router_gateway.auth import Principal
from web_router_gateway.budgets import ensure_window, estimate_micros
from web_router_gateway.budgets.key_windows import open_windows
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.execution.constants import KEY_LEDGER, LEDGER_LIMIT_MICROS, TEAM_BUDGET

DAY, WEEK, MONTH = "day", "week", "month"


def period_start(period: str, now: datetime, timezone: str) -> str:
    """The first day of the ``period`` that holds ``now`` in ``timezone``, as an ISO date."""
    today = now.astimezone(ZoneInfo(timezone)).date()
    if period == WEEK:
        return (today - timedelta(days=today.weekday())).isoformat()
    if period == MONTH:
        return date(today.year, today.month, 1).isoformat()
    return today.isoformat()


def windows_for(connection: Connection, config: GatewayConfig, principal: Principal, now: datetime) -> list[int]:
    """Open (on first use) and return the ids of every window a call by ``principal`` is held in."""
    zone = config.budgets.timezone
    ledger = KEY_LEDGER.format(kid=principal.kid)
    found = [ensure_window(connection, ledger, period_start(DAY, now, zone), LEDGER_LIMIT_MICROS, hard=False)]
    found += open_windows(connection, principal.kid, timezone=zone, now=now)
    team = next((one for one in config.teams if one.id == principal.team), None)
    if team is None:
        return found
    for budget in team.budgets:
        budget_id = TEAM_BUDGET.format(team=team.id, period=budget.period)
        limit = estimate_micros(Decimal(str(budget.limit_usd)))
        found.append(ensure_window(connection, budget_id, period_start(budget.period, now, zone), limit, hard=True))
    return found
