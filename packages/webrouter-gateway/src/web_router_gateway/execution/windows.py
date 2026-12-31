"""The budget windows one call is held in: its key's soft ledger window, each hard budget of its team, each
budget set on the key itself, and the budget shared by the keys of the member who made it.

A window is opened on first use for the period that contains ``now`` in the budget time zone: a day, a week
starting on Monday, or a calendar month. The key's ledger window is daily and never refuses; it exists so every
call, budgeted or not, has a reservation for its spend events to belong to.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from functools import partial

from sqlalchemy import Connection

from web_router_gateway.auth import Principal
from web_router_gateway.budgets import Outcome, estimate_micros
from web_router_gateway.budgets.key_windows import open_member_window, open_windows
from web_router_gateway.budgets.periods import Period
from web_router_gateway.budgets.windows import classify, current_window, use_window
from web_router_gateway.budgets.zones import budget_timezone
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.execution.constants import KEY_LEDGER, LEDGER_LIMIT_MICROS, MIN_HOLD_MICROS, TEAM_BUDGET


def windows_for(connection: Connection, config: GatewayConfig, principal: Principal, now: datetime) -> list[int]:
    """Open (on first use) and return the ids of every window a call by ``principal`` is held in."""
    timezone = config.budgets.timezone
    with connection.begin():
        # Bare dates, as the release before schema 10 looks these windows up: running both must not open two.
        use = partial(use_window, connection, now=now, zone=budget_timezone(connection, timezone), date_only=True)
        found = [use(KEY_LEDGER.format(kid=principal.kid), "day", LEDGER_LIMIT_MICROS, hard=False)]
        # Sorted, so gateways that list a team's budgets in another order lock them in the same one: no deadlock.
        for budget_id, period, limit in sorted(team_budgets(config, principal.team)):
            found.append(use(budget_id, period, limit, hard=True))
    # After that transaction: each of these runs its own.
    found += open_windows(connection, principal.kid, timezone=timezone, now=now)
    if principal.team is not None and principal.issued_by is not None:
        found.append(open_member_window(connection, principal.team, principal.issued_by, timezone=timezone, now=now))
    return found


def team_budgets(config: GatewayConfig, team_id: str | None) -> list[tuple[str, Period, int]]:
    """Each hard budget of the team ``team_id`` a call is held in: its windows' budget id, its period and limit."""
    team = next((one for one in config.teams if one.id == team_id), None)
    if team is None:
        return []
    return [
        (TEAM_BUDGET.format(team=team.id, period=one.period), one.period, estimate_micros(Decimal(str(one.limit_usd))))
        for one in team.budgets
    ]


def team_budget_used_up(
    connection: Connection, config: GatewayConfig, team_id: str | None, now: datetime
) -> bool | None:
    """Whether a team budget refuses every call this period, as a hold would be refused; ``None`` when none applies.

    Reads the windows without opening any: a window not open yet holds no spend.
    """
    budgets = team_budgets(config, team_id)
    if not budgets:
        return None
    zone = budget_timezone(connection, config.budgets.timezone)
    found = [current_window(connection, budget_id, period, now, zone)[1] for budget_id, period, _ in budgets]
    return classify([one for one in found if one is not None], MIN_HOLD_MICROS) is Outcome.BUDGET_EXCEEDED
