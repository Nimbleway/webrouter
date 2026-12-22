"""A key's budgets and what it has spent against them, read from the budget windows.

A budget is one limit per period on one key. Its windows (``budget_windows``) open on the key's first
reservation in each period, under :func:`budget_id`; until then the period shows nothing spent. Changing
a limit leaves a window already open alone, so the new limit applies from the next period; a switch
between hard and soft applies to the open window at once, and so does a new lifetime limit, which has no
next period. ``timezone`` is the zone gateway.yaml sets, or ``None`` for the stored one.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation

from sqlalchemy import Connection, Engine, RowMapping, delete, select, update
from sqlalchemy.dialects import postgresql, sqlite

from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.budgets.money import settled_micros
from web_router_gateway.budgets.periods import PERIODS, Period, period_end
from web_router_gateway.budgets.windows import current_window, open_window
from web_router_gateway.budgets.zones import budget_timezone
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
    hard: bool = True,
    timezone: str | None = None,
    now: datetime | None = None,
) -> None:
    """Set the key's budget for ``period``, or remove it when ``micros`` is ``None``.

    The current window, if open, takes the new hard/soft setting in the same transaction.
    """
    with engine.begin() as connection:
        write_budget(connection, kid, period, micros, hard=hard, timezone=timezone, now=now)


def write_budget(
    connection: Connection,
    kid: str,
    period: Period,
    micros: int | None,
    *,
    hard: bool = True,
    timezone: str | None = None,
    now: datetime | None = None,
) -> None:
    """:func:`set_budget` inside the caller's open transaction."""
    where = (key_budgets.c.kid == kid, key_budgets.c.period == period)
    if micros is None:
        connection.execute(delete(key_budgets).where(*where))
        return
    values = {"limit_micros": micros, "hard": hard, "updated_at": datetime.now(UTC)}
    dialect = postgresql if connection.dialect.name == "postgresql" else sqlite
    upsert = dialect.insert(key_budgets).values(kid=kid, period=period, **values)
    connection.execute(upsert.on_conflict_do_update(index_elements=["kid", "period"], set_=values))
    zone = budget_timezone(connection, timezone)
    _, window = current_window(connection, budget_id(kid, period), period, now or datetime.now(UTC), zone)
    if window is not None:
        changed = {"hard": hard, "limit_micros": micros} if period == "lifetime" else {"hard": hard}
        connection.execute(update(budget_windows).where(budget_windows.c.id == window["id"]).values(**changed))


def read_usage(
    engine: Engine, kid: str, *, timezone: str | None = None, now: datetime | None = None
) -> list[BudgetUsage]:
    """Every budget on the key, in period order, with what its current window holds."""
    with engine.connect() as connection:
        return usage_in(connection, kid, timezone=timezone, now=now)


def usage_in(
    connection: Connection, kid: str, *, timezone: str | None = None, now: datetime | None = None
) -> list[BudgetUsage]:
    """:func:`read_usage` on the caller's connection, inside its transaction if one is open."""
    moment = now or datetime.now(UTC)
    rows = connection.execute(select(key_budgets).where(key_budgets.c.kid == kid)).mappings().all()
    zone = budget_timezone(connection, timezone)
    return [
        _usage(row, *current_window(connection, budget_id(kid, row["period"]), row["period"], moment, zone))
        for row in sorted(rows, key=lambda r: PERIODS.index(r["period"]))
    ]


def open_windows(
    connection: Connection, kid: str, *, timezone: str | None = None, now: datetime | None = None
) -> list[int]:
    """The ids of the key's current windows, opened at each budget's limit if new: what a reservation draws on.

    ``connection`` must have no transaction open. The budget rows stay locked until the windows are open, so
    a concurrent change to them waits and then applies to those windows instead of being missed, and two calls
    that disagree on the time zone, one of them having read it before a change, still open one window.
    """
    moment = now or datetime.now(UTC)
    query = select(key_budgets).where(key_budgets.c.kid == kid).order_by(key_budgets.c.period).with_for_update()
    with connection.begin():
        rows = connection.execute(query).mappings().all()
        zone = budget_timezone(connection, timezone)
        return [_open(connection, row, moment, zone) for row in rows]


def _open(connection: Connection, row: RowMapping, moment: datetime, zone: str) -> int:
    period, budget = row["period"], budget_id(row["kid"], row["period"])
    start, window = current_window(connection, budget, period, moment, zone)
    if window is not None:
        return int(window["id"])
    limit, ends_at = int(row["limit_micros"]), period_end(period, start, zone)
    return open_window(connection, budget, start, limit, hard=bool(row["hard"]), ends_at=ends_at)


def _usage(row: RowMapping, start: str, window: RowMapping | None) -> BudgetUsage:
    configured = (row["period"], int(row["limit_micros"]), bool(row["hard"]), start)
    if window is None:
        return BudgetUsage(*configured, None, None, 0, 0, 0)
    money = (int(window["spent_micros"]), int(window["reserved_micros"]), int(window["overage_micros"]))
    return BudgetUsage(*configured, int(window["limit_micros"]), bool(window["hard"]), *money)
