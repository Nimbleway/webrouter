"""A key's budgets and what it has spent against them, read from the budget windows.

A budget is one limit per period on one key. Its windows (``budget_windows``) open on the key's first
reservation in each period, under :func:`budget_id`; until then the period shows nothing spent. Changing
a limit leaves a window already open alone, so the new limit applies from the next period; a switch
between hard and soft applies to the open window at once, and a change that does not state it keeps it.
A new lifetime limit also applies at once, as there is no next period. ``timezone`` is the zone
gateway.yaml sets, or ``None`` for the stored one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from sqlalchemy import Connection, Engine, RowMapping, delete, select, update
from sqlalchemy.dialects import postgresql, sqlite

from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.budgets.money import settled_micros
from web_router_gateway.budgets.periods import PERIODS, Period
from web_router_gateway.budgets.windows import Window, current_window
from web_router_gateway.budgets.zones import budget_timezone
from web_router_gateway.storage.engine import transaction
from web_router_gateway.storage.models import budget_windows, key_budgets
from web_router_gateway.storage.models.key_budgets import budget_id

MAX_LIMIT_MICROS = 2**63 - 1  # the BigInteger column
MSG_BAD_LIMIT = "a budget limit is a positive amount in US dollars, such as 5 or 12.50"
MSG_BAD_PERIOD = "a budget period is one of: " + ", ".join(PERIODS)


@dataclass(frozen=True)
class BudgetUsage:
    """One budget and its current window; the ``window_`` fields are ``None`` until the window opens.

    An open window keeps the limit it opened with until the period ends; it follows the key's hard/soft setting.
    """

    period: Period
    limit_micros: int
    hard: bool
    period_start: str
    window_limit_micros: int | None
    window_hard: bool | None
    spent_micros: int
    reserved_micros: int
    overage_micros: int


def limit_micros(usd: str | float | Decimal) -> int:
    """A dollar amount as micro-dollars; anything not a positive finite amount is refused."""
    try:
        amount = Decimal(str(usd))
    except InvalidOperation:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_LIMIT) from None
    # adjusted() is the exponent of the leading digit: refusing 13 and up (ten trillion dollars)
    # keeps an amount like 1e999999 from overflowing the conversion; the cap below is exact.
    if not amount.is_finite() or amount.adjusted() >= 13 or not 0 < settled_micros(amount) <= MAX_LIMIT_MICROS:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_LIMIT)
    return settled_micros(amount)


def check_period(period: str) -> Period:
    for known in PERIODS:
        if period == known:
            return known
    raise AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_PERIOD)


def set_budget(
    engine: Engine | Connection,
    kid: str,
    period: Period,
    micros: int | None,
    *,
    hard: bool | None = None,
    timezone: str | None = None,
    now: datetime | None = None,
) -> None:
    """Set the key's budget for ``period``, or remove it when ``micros`` is ``None``.

    ``hard=None`` keeps the budget's setting (hard for a new one). A stated setting reaches the current
    window, if open, in the same transaction.
    """
    with transaction(engine) as connection:
        write_budget(connection, kid, period, micros, hard=hard, timezone=timezone, now=now)


def write_budget(
    connection: Connection,
    kid: str,
    period: Period,
    micros: int | None,
    *,
    hard: bool | None = None,
    timezone: str | None = None,
    now: datetime | None = None,
) -> None:
    """:func:`set_budget` inside the caller's open transaction."""
    where = (key_budgets.c.kid == kid, key_budgets.c.period == period)
    if micros is None:
        connection.execute(delete(key_budgets).where(*where))
        return
    values: dict[str, object] = {"limit_micros": micros, "updated_at": datetime.now(UTC)}
    if hard is not None:  # not stated: an existing budget keeps its setting, a new one is hard
        values["hard"] = hard
    dialect = postgresql if connection.dialect.name == "postgresql" else sqlite
    upsert = dialect.insert(key_budgets).values(kid=kid, period=period, **{"hard": True, **values})
    connection.execute(upsert.on_conflict_do_update(index_elements=["kid", "period"], set_=values))
    zone = budget_timezone(connection, timezone)
    _, window = current_window(connection, budget_id(kid, period), period, now or datetime.now(UTC), zone)
    if window is None:
        return
    # The stored setting, not ``hard``: a lifetime window has no next period to pick it up in.
    changed: dict[str, object] = {"hard": select(key_budgets.c.hard).where(*where).scalar_subquery()}
    if period == "lifetime":
        changed["limit_micros"] = micros
    connection.execute(update(budget_windows).where(budget_windows.c.id == window.id).values(**changed))


def read_usage(
    engine: Engine | Connection, kid: str, *, timezone: str | None = None, now: datetime | None = None
) -> list[BudgetUsage]:
    """Every budget on the key, in period order, with what its current window holds."""
    with transaction(engine) as connection:
        return usage_in(connection, kid, timezone=timezone, now=now)


def usage_in(
    connection: Connection, kid: str, *, timezone: str | None = None, now: datetime | None = None
) -> list[BudgetUsage]:
    """:func:`read_usage` on the caller's connection, inside its transaction if one is open."""
    moment = now or datetime.now(UTC)
    rows = connection.execute(select(key_budgets).where(key_budgets.c.kid == kid)).mappings().all()
    zone = budget_timezone(connection, timezone)
    return [
        usage_of(row, *current_window(connection, budget_id(kid, row["period"]), row["period"], moment, zone))
        for row in sorted(rows, key=lambda r: PERIODS.index(r["period"]))
    ]


def usage_of(row: RowMapping | dict[str, Any], start: str, window: Window | None) -> BudgetUsage:
    """The budget ``row`` sets, with what its current period's ``window``, if open, holds."""
    configured = (row["period"], int(row["limit_micros"]), bool(row["hard"]), start)
    if window is None:
        return BudgetUsage(*configured, None, None, 0, 0, 0)
    return BudgetUsage(*configured, window.limit, window.hard, window.spent, window.reserved, window.overage)
