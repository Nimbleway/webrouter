"""A key's budgets and what it has spent against them, read from the budget windows.

A budget is one limit per period on one key. Its windows (``budget_windows``) open on the key's first
reservation in each period, under :func:`budget_id`; until then the period shows nothing spent. Changing
a limit leaves a window already open alone, so the new limit applies from the next period; a switch
between hard and soft applies to the open window at once, and a change that does not state it keeps it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import Connection, Engine, RowMapping, delete, select, update
from sqlalchemy.dialects import postgresql, sqlite

from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.budgets.money import settled_micros
from web_router_gateway.budgets.periods import PERIODS, Period, period_start
from web_router_gateway.budgets.windows import open_window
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
    engine: Engine,
    kid: str,
    period: Period,
    micros: int | None,
    *,
    hard: bool | None = None,
    timezone: str = "UTC",
    now: datetime | None = None,
) -> None:
    """Set the key's budget for ``period``, or remove it when ``micros`` is ``None``.

    ``hard=None`` keeps the budget's setting (hard for a new one). A stated setting reaches the current
    window, if open, in the same transaction.
    """
    with engine.begin() as connection:
        write_budget(connection, kid, period, micros, hard=hard, timezone=timezone, now=now)


def write_budget(
    connection: Connection,
    kid: str,
    period: Period,
    micros: int | None,
    *,
    hard: bool | None = None,
    timezone: str = "UTC",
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
    if hard is None:
        return
    start = period_start(period, now or datetime.now(UTC), timezone)
    current = (budget_windows.c.budget_id == budget_id(kid, period), budget_windows.c.period_start == start)
    connection.execute(update(budget_windows).where(*current).values(hard=hard))


def read_usage(engine: Engine, kid: str, *, timezone: str = "UTC", now: datetime | None = None) -> list[BudgetUsage]:
    """Every budget on the key, in period order, with what its current window holds."""
    with engine.connect() as connection:
        return usage_in(connection, kid, timezone=timezone, now=now)


def usage_in(
    connection: Connection, kid: str, *, timezone: str = "UTC", now: datetime | None = None
) -> list[BudgetUsage]:
    """:func:`read_usage` on the caller's connection, inside its transaction if one is open."""
    moment = now or datetime.now(UTC)
    rows = connection.execute(select(key_budgets).where(key_budgets.c.kid == kid)).mappings().all()
    found = []
    for row in sorted(rows, key=lambda r: PERIODS.index(r["period"])):
        start = period_start(row["period"], moment, timezone)
        found.append(_usage(row, start, _window(connection, budget_id(kid, row["period"]), start)))
    return found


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


def _usage(row: RowMapping, start: str, window: RowMapping | None) -> BudgetUsage:
    configured = (row["period"], int(row["limit_micros"]), bool(row["hard"]), start)
    if window is None:
        return BudgetUsage(*configured, None, None, 0, 0, 0)
    money = (int(window["spent_micros"]), int(window["reserved_micros"]), int(window["overage_micros"]))
    return BudgetUsage(*configured, int(window["limit_micros"]), bool(window["hard"]), *money)


def _window(connection: Connection, budget: str, start: str) -> RowMapping | None:
    where = (budget_windows.c.budget_id == budget, budget_windows.c.period_start == start)
    return connection.execute(select(budget_windows).where(*where)).mappings().one_or_none()
