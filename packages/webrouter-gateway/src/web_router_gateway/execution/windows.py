"""The budget windows one call is held in: its key's soft ledger window, each hard budget of its team, each
budget set on the key itself, and the budget shared by the keys of the member who made it.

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
from web_router_gateway.budgets import Outcome, ensure_window, estimate_micros
from web_router_gateway.budgets.key_windows import open_member_window, open_windows, read_member_window
from web_router_gateway.budgets.windows import Window, classify, read_window
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.execution.constants import KEY_LEDGER, LEDGER_LIMIT_MICROS, MIN_HOLD_MICROS, TEAM_BUDGET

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
    if principal.team is not None and principal.issued_by is not None:
        found.append(open_member_window(connection, principal.team, principal.issued_by, timezone=zone, now=now))
    for budget, start, limit in team_budgets(config, principal.team, now):
        found.append(ensure_window(connection, budget, start, limit, hard=True))
    return found


def team_budgets(config: GatewayConfig, team_id: str | None, now: datetime) -> list[tuple[str, str, int]]:
    """Each hard budget of the team ``team_id`` a call is held in: its window's budget id, period start and limit."""
    team = next((one for one in config.teams if one.id == team_id), None)
    if team is None:
        return []
    zone = config.budgets.timezone
    return [
        (
            TEAM_BUDGET.format(team=team.id, period=one.period),
            period_start(one.period, now, zone),
            estimate_micros(Decimal(str(one.limit_usd))),
        )
        for one in team.budgets
    ]


def team_budget_used_up(
    connection: Connection, config: GatewayConfig, team_id: str | None, now: datetime
) -> bool | None:
    """Whether a team budget refuses every call this period, as a hold would be refused; ``None`` when none applies.

    Reads the windows without opening any: a window not open yet holds no spend.
    """
    budgets = team_budgets(config, team_id, now)
    if not budgets:
        return None
    found = [read_window(connection, budget, start) for budget, start, _ in budgets]
    return _used_up(found)


def member_budget_used_up(
    connection: Connection, config: GatewayConfig, team: str, member: str | None, now: datetime
) -> bool | None:
    """:func:`team_budget_used_up` for the budget shared by the keys ``member`` made; ``None`` for a key no member
    made."""
    if member is None:
        return None
    return _used_up([read_member_window(connection, team, member, timezone=config.budgets.timezone, now=now)])


def _used_up(found: list[Window | None]) -> bool:
    return classify([one for one in found if one is not None], MIN_HOLD_MICROS) is Outcome.BUDGET_EXCEEDED
