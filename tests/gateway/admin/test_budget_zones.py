"""Changing the budget time zone: no period gets a second limit, no spend is lost, and a lifetime budget ignores it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, select
from tests.gateway.admin.conftest import Cli

from web_router_gateway.admin import budgets, keys, operations
from web_router_gateway.admin.command import EXIT_REFUSED
from web_router_gateway.budgets import Outcome, key_windows, reserve, settle
from web_router_gateway.budgets.periods import Period
from web_router_gateway.storage.models import budget_windows

LIMIT = 1_000_000


def _hold(engine: Engine, kid: str, call: str, micros: int, now: datetime) -> Outcome:
    with engine.connect() as connection:
        windows = key_windows.open_windows(connection, kid, now=now)
        return reserve(connection, call, windows, micros, expires_at=2**40).outcome


@pytest.mark.parametrize(
    ("period", "old", "new", "changed", "opens"),
    [
        ("day", "UTC", "Asia/Tokyo", "2026-12-17T16:00Z", "2026-12-18T00:00Z"),
        ("day", "UTC", "America/New_York", "2026-12-17T16:00Z", "2026-12-18T05:00Z"),
        # Berlin's 25-hour day ends at 23:00 UTC; New York reaches the 26th at 04:00 UTC.
        ("day", "Europe/Berlin", "America/New_York", "2026-10-25T12:00Z", "2026-10-26T04:00Z"),
        # New York's 23-hour day ends at 04:00 UTC, when Berlin is already on the 9th.
        ("day", "America/New_York", "Europe/Berlin", "2026-03-08T23:30Z", "2026-03-09T04:00Z"),
    ],
)
def test_a_zone_change_waits_for_the_period_to_end_in_both_zones(
    engine: Engine, period: Period, old: str, new: str, changed: str, opens: str
) -> None:
    before, boundary = datetime.fromisoformat(changed), datetime.fromisoformat(opens)
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, period, LIMIT)
    operations.set_timezone(engine, old, None)
    assert _hold(engine, kid, "old", LIMIT, before) is Outcome.ADMITTED
    operations.set_timezone(engine, new, None)

    last = boundary - timedelta(seconds=1)
    assert _hold(engine, kid, "early", 1, before) is Outcome.TEMPORARILY_RESERVED
    assert _hold(engine, kid, "last", 1, last) is Outcome.TEMPORARILY_RESERVED
    assert _hold(engine, kid, "new", LIMIT, boundary) is Outcome.ADMITTED

    with engine.connect() as connection:
        assert settle(connection, "old", LIMIT - 1)  # after its period ended
        money = select(budget_windows.c.spent_micros, budget_windows.c.reserved_micros).order_by(budget_windows.c.id)
        windows = [tuple(row) for row in connection.execute(money)]
    assert windows == [(LIMIT - 1, 0), (0, LIMIT)], "the late spend stays in the window it was reserved in"


def test_usage_shows_the_running_period_after_a_zone_change(engine: Engine) -> None:
    now = datetime(2026, 12, 17, 16, tzinfo=UTC)  # already the 18th in Tokyo
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "day", LIMIT)
    assert _hold(engine, kid, "held", 400, now) is Outcome.ADMITTED
    operations.set_timezone(engine, "Asia/Tokyo", None)
    [usage] = budgets.read_usage(engine, kid, now=now)
    assert (usage.period_start, usage.reserved_micros) == ("2026-12-17T00:00:00+00:00", 400)


def test_a_zone_a_day_behind_opens_no_window_for_an_earlier_day(engine: Engine) -> None:
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "day", LIMIT)
    operations.set_timezone(engine, "Pacific/Kiritimati", None)
    assert _hold(engine, kid, "old", LIMIT, datetime(2026, 12, 17, 12, tzinfo=UTC)) is Outcome.ADMITTED  # its 18th
    operations.set_timezone(engine, "Pacific/Midway", None)
    ended = datetime(2026, 12, 18, 10, tzinfo=UTC)  # that window's end, and still the 17th in Midway
    assert _hold(engine, kid, "new", 1, ended) is Outcome.TEMPORARILY_RESERVED


@pytest.mark.parametrize("configured", [None, "Pacific/Honolulu"])
def test_a_hard_or_soft_switch_reaches_a_window_kept_open_by_the_zone_in_force(
    engine: Engine, configured: str | None
) -> None:
    now = datetime(2026, 12, 17, 12, tzinfo=UTC)
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "day", LIMIT)
    with engine.connect() as connection:
        key_windows.open_windows(connection, kid, now=now)
    if configured is None:
        operations.set_timezone(engine, "Pacific/Honolulu", None)
    later = now + timedelta(hours=17)  # the 18th in UTC, still the 17th in Honolulu
    budgets.set_budget(engine, kid, "day", LIMIT, hard=False, timezone=configured, now=later)
    [usage] = budgets.read_usage(engine, kid, timezone=configured, now=later)
    assert usage.window_hard is False


def test_a_lifetime_budget_keeps_one_window_and_takes_a_new_limit_at_once(engine: Engine) -> None:
    now = datetime(2026, 12, 17, 12, tzinfo=UTC)
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "lifetime", LIMIT)
    assert _hold(engine, kid, "first", LIMIT, now) is Outcome.ADMITTED
    operations.set_timezone(engine, "Asia/Tokyo", None)
    years_later = now.replace(year=2036)
    assert _hold(engine, kid, "later", 1, years_later) is Outcome.TEMPORARILY_RESERVED
    budgets.set_budget(engine, kid, "lifetime", 2 * LIMIT)
    assert _hold(engine, kid, "raised", LIMIT, years_later) is Outcome.ADMITTED


def test_a_lifetime_budget_set_again_is_as_hard_as_it_says(engine: Engine) -> None:
    now = datetime(2026, 12, 17, 12, tzinfo=UTC)
    kid = keys.create_key(engine, "ci-bot").kid
    budgets.set_budget(engine, kid, "lifetime", LIMIT, hard=False)
    assert _hold(engine, kid, "soft", 2 * LIMIT, now) is Outcome.ADMITTED
    budgets.set_budget(engine, kid, "lifetime", None)
    budgets.set_budget(engine, kid, "lifetime", LIMIT)
    assert _hold(engine, kid, "hard", 1, now) is Outcome.TEMPORARILY_RESERVED


def test_the_cli_shows_and_changes_the_zone(cli: Cli) -> None:
    assert cli("admin", "timezone")[1] == "UTC\n"
    code, out, err = cli("admin", "timezone", "Asia/Tokyo")
    assert (code, out) == (0, "Asia/Tokyo\n") and "whichever is later" in err
    for unknown in ("Mars/Olympus", "utc", "europe/berlin"):  # a Mac loads the last two, a Linux host does not
        code, _, err = cli("admin", "timezone", unknown)
        assert code == EXIT_REFUSED and "must be a time zone name" in err and unknown not in err
    assert cli("admin", "timezone")[1] == "Asia/Tokyo\n"
    code, _, err = cli("admin", "keys", "create", "ci-bot", "--limit", "5", "--period", "day")
    assert code == 0 and "T00:00:00+09:00" in err


def test_a_zone_in_gateway_yaml_wins_and_locks_the_cli(cli: Cli) -> None:
    assert cli("admin", "timezone", "Asia/Tokyo")[0] == 0
    cli.use_timezone("Europe/Berlin")
    assert cli("admin", "timezone")[1] == "Europe/Berlin\n"
    code, _, err = cli("admin", "timezone", "UTC")
    assert code == EXIT_REFUSED and "gateway.yaml sets budgets.timezone" in err
