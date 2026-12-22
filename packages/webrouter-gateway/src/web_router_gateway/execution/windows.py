"""The budget windows one call is held in: its key's soft ledger window, each hard budget of its team, and each
budget set on the key itself.

A window is opened on first use for the period that contains ``now`` in the budget time zone: a day, a week
starting on Monday, or a calendar month. The key's ledger window is daily and never refuses; it exists so every
call, budgeted or not, has a reservation for its spend events to belong to.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from sqlalchemy import Connection

from web_router_gateway.auth import Principal
from web_router_gateway.budgets import estimate_micros
from web_router_gateway.budgets.key_windows import open_windows
from web_router_gateway.budgets.periods import Period
from web_router_gateway.budgets.windows import use_window
from web_router_gateway.budgets.zones import budget_timezone
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.execution.constants import KEY_LEDGER, LEDGER_LIMIT_MICROS, TEAM_BUDGET


def windows_for(connection: Connection, config: GatewayConfig, principal: Principal, now: datetime) -> list[int]:
    """Open (on first use) and return the ids of every window a call by ``principal`` is held in."""
    limits: list[tuple[str, Period, int, bool]] = [
        (KEY_LEDGER.format(kid=principal.kid), "day", LEDGER_LIMIT_MICROS, False)
    ]
    team = next((one for one in config.teams if one.id == principal.team), None)
    for budget in team.budgets if team is not None else []:
        budget_id = TEAM_BUDGET.format(team=principal.team, period=budget.period)
        limits.append((budget_id, budget.period, estimate_micros(Decimal(str(budget.limit_usd))), True))
    with connection.begin():
        zone = budget_timezone(connection, config.budgets.timezone)
        found = [
            use_window(connection, budget_id, period, limit, hard=hard, now=now, zone=zone)
            for budget_id, period, limit, hard in limits
        ]
    # After that transaction: open_windows runs its own.
    return found + open_windows(connection, principal.kid, timezone=config.budgets.timezone, now=now)
