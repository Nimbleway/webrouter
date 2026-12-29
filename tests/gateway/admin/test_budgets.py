"""A key's budgets: dollar limits as micro-dollars, one per period, and spend read from its open windows."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, select

from web_router_gateway.admin import budgets, keys
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.admin.views import usage_text, usage_view
from web_router_gateway.budgets import Outcome, key_windows, reserve, settle
from web_router_gateway.storage.models import budget_windows

NOW = datetime(2026, 12, 17, 12, tzinfo=UTC)


@pytest.mark.parametrize(("usd", "micros"), [("5", 5_000_000), (12.5, 12_500_000), ("0.000001", 1)])
def test_a_limit_is_read_as_micro_dollars(usd: str | float, micros: int) -> None:
    assert budgets.limit_micros(usd) == micros


@pytest.mark.parametrize(
    "usd", ["0", "-1", "nan", "inf", "-inf", "five", "", "0.0000001", "9223372036855", "1e999999", "1e13"]
)
def test_a_limit_that_is_not_a_positive_amount_is_refused(usd: str) -> None:
    with pytest.raises(AdminError, match="positive amount") as refused:
        budgets.limit_micros(usd)
    assert refused.value.code is AdminCode.INVALID_REQUEST


@pytest.mark.parametrize("period", ["year", "Day", "", "days"])
def test_an_unknown_period_is_refused(period: str) -> None:
    with pytest.raises(AdminError, match="one of: day, week, month"):
        budgets.check_period(period)


def test_set_replace_and_clear(engine: Engine) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "month", 50_000_000, hard=False)
    budgets.set_budget(engine, kid, "day", 5_000_000)
    budgets.set_budget(engine, kid, "day", 7_000_000)
    found = budgets.read_usage(engine, kid, now=NOW)
    assert [(b.period, b.limit_micros, b.hard) for b in found] == [
        ("day", 7_000_000, True),
        ("month", 50_000_000, False),
    ]
    assert found[0].window_limit_micros is None and found[0].spent_micros == 0
    budgets.set_budget(engine, kid, "day", None)
    assert [b.period for b in budgets.read_usage(engine, kid, now=NOW)] == ["month"]


def test_spend_is_read_from_the_current_window(engine: Engine) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "day", 5_000_000)
    with engine.connect() as connection:
        windows = key_windows.open_windows(connection, kid, now=NOW)
        assert reserve(connection, "call-1", windows, 1_000_000, expires_at=2**40).outcome is Outcome.ADMITTED
        assert settle(connection, "call-1", 1_250_000)
        assert reserve(connection, "call-2", windows, 500_000, expires_at=2**40).outcome is Outcome.ADMITTED
    (day,) = budgets.read_usage(engine, kid, now=NOW)
    assert (day.window_limit_micros, day.spent_micros, day.reserved_micros, day.overage_micros) == (
        5_000_000,
        1_250_000,
        500_000,
        250_000,
    )
    (tomorrow,) = budgets.read_usage(engine, kid, now=NOW.replace(day=18))
    assert (tomorrow.window_limit_micros, tomorrow.spent_micros) == (None, 0)
    with engine.connect() as connection:
        windows = key_windows.open_windows(connection, kid, now=NOW.replace(day=18))
        reserve(connection, "call-3", windows, 300_000, expires_at=2**40)
    (tomorrow,) = budgets.read_usage(engine, kid, now=NOW.replace(day=18))
    assert (tomorrow.window_limit_micros, tomorrow.reserved_micros) == (5_000_000, 300_000)


def test_a_new_limit_leaves_the_open_window_alone(engine: Engine) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "week", 5_000_000)
    with engine.connect() as connection:
        key_windows.open_windows(connection, kid, now=NOW)
    budgets.set_budget(engine, kid, "week", 9_000_000, now=NOW)
    (week,) = budgets.read_usage(engine, kid, now=NOW)
    assert (week.limit_micros, week.window_limit_micros) == (9_000_000, 5_000_000)
    text = usage_text(usage_view(keys.find_key(engine, "ci-bot"), [week]))
    assert "week budget $5.00 (hard)" in text and "the limit becomes $9.00 from the next week" in text


def test_a_switch_between_hard_and_soft_applies_to_the_open_window(engine: Engine) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "day", 1_000_000)
    with engine.connect() as connection:
        windows = key_windows.open_windows(connection, kid, now=NOW)
        assert reserve(connection, "over", windows, 2_000_000, expires_at=2**40).outcome is Outcome.BUDGET_EXCEEDED
        budgets.set_budget(engine, kid, "day", 1_000_000, hard=False, now=NOW)
        assert reserve(connection, "soft", windows, 2_000_000, expires_at=2**40).outcome is Outcome.ADMITTED
        assert settle(connection, "soft", 2_000_000)
        assert budgets.read_usage(engine, kid, now=NOW)[0].window_hard is False
        budgets.set_budget(engine, kid, "day", 1_000_000, hard=True, now=NOW)
        assert reserve(connection, "hard", windows, 1, expires_at=2**40).outcome is Outcome.BUDGET_EXCEEDED
    (day,) = budgets.read_usage(engine, kid, now=NOW)
    assert (day.hard, day.window_hard) == (True, True)
    (tomorrow,) = budgets.read_usage(engine, kid, now=NOW.replace(day=18))
    assert tomorrow.window_hard is None
    with engine.connect() as connection:
        key_windows.open_windows(connection, kid, now=NOW.replace(day=18))
    budgets.set_budget(engine, kid, "day", 1_000_000, hard=False, now=NOW.replace(day=18))
    with engine.connect() as connection:
        kinds = connection.execute(select(budget_windows.c.hard).order_by(budget_windows.c.id)).scalars().all()
    assert kinds == [True, False]  # the ended window is left alone


def test_a_soft_budget_opens_a_soft_window(engine: Engine) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "day", 1_000_000, hard=False)
    with engine.connect() as connection:
        windows = key_windows.open_windows(connection, kid, now=NOW)
        assert reserve(connection, "over", windows, 2_000_000, expires_at=2**40).outcome is Outcome.ADMITTED
    assert budgets.read_usage(engine, kid, now=NOW)[0].window_hard is False


def test_a_held_amount_lowers_what_is_left(engine: Engine) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "day", 5_000_000)
    with engine.connect() as connection:
        windows = key_windows.open_windows(connection, kid, now=NOW)
        assert reserve(connection, "held", windows, 2_000_000, expires_at=2**40).outcome is Outcome.ADMITTED
    (day,) = usage_view(keys.find_key(engine, "ci-bot"), budgets.read_usage(engine, kid, now=NOW))["budgets"]
    assert (day["spent_micros"], day["remaining_micros"], day["remaining_usd"]) == (0, 3_000_000, "$3.00")


def test_open_windows_reuses_the_same_window(engine: Engine) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "day", 5_000_000)
    with engine.connect() as connection:
        assert key_windows.open_windows(connection, kid, now=NOW) == key_windows.open_windows(connection, kid, now=NOW)


def test_a_budget_added_mid_period_starts_at_zero_and_one_set_again_does_not(engine: Engine) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    for call, period in (("first", "week"), ("second", "day")):
        budgets.set_budget(engine, kid, period, 5_000_000, now=NOW)  # type: ignore[arg-type]
        with engine.connect() as connection:
            windows = key_windows.open_windows(connection, kid, now=NOW)
            assert reserve(connection, call, windows, 1_000_000, expires_at=2**40).outcome is Outcome.ADMITTED
            assert settle(connection, call, 1_000_000)
    budgets.set_budget(engine, kid, "week", None)
    budgets.set_budget(engine, kid, "week", 9_000_000, now=NOW)
    found = budgets.read_usage(engine, kid, now=NOW)
    assert [(b.window_limit_micros, b.spent_micros) for b in found] == [(5_000_000, 1_000_000), (5_000_000, 2_000_000)]
