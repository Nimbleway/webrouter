"""Budget periods start at local midnight: day, ISO week from Monday, month, honouring DST."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from web_router_gateway.budgets.periods import Period, period_end, period_start

# Thursday 2026-12-17, 23:30 UTC.
LATE_THURSDAY = datetime(2026, 12, 17, 23, 30, tzinfo=UTC)


@pytest.mark.parametrize(
    ("period", "zone", "expected"),
    [
        ("day", "UTC", "2026-12-17T00:00:00+00:00"),
        ("week", "UTC", "2026-12-14T00:00:00+00:00"),
        ("month", "UTC", "2026-12-01T00:00:00+00:00"),
        ("day", "Asia/Jerusalem", "2026-12-18T00:00:00+02:00"),
        ("week", "America/New_York", "2026-12-14T00:00:00-05:00"),
    ],
)
def test_period_start(period: str, zone: str, expected: str) -> None:
    assert period_start(period, LATE_THURSDAY, zone) == expected  # type: ignore[arg-type]


def test_a_month_that_began_before_a_dst_change_keeps_its_own_offset() -> None:
    after_change = datetime(2026, 3, 20, 12, tzinfo=UTC)  # New York moved to -04:00 on 8 March
    assert period_start("month", after_change, "America/New_York") == "2026-03-01T00:00:00-05:00"


def test_a_day_whose_midnight_repeats_has_one_start() -> None:
    first_midnight = datetime(2026, 10, 25, 0, tzinfo=UTC)  # an hour later the Azores go back from 01:00 to 00:00
    starts = {period_start("day", first_midnight + timedelta(hours=h), "Atlantic/Azores") for h in range(25)}
    assert starts == {"2026-10-25T00:00:00+00:00"}


@pytest.mark.parametrize(
    ("period", "start", "hours"),
    [
        ("day", "2026-03-08", 23),
        ("day", "2026-11-01", 25),
        ("week", "2026-03-02", 7 * 24 - 1),
        ("month", "2026-11-01", 30 * 24 + 1),
        ("month", "2026-12-01", 31 * 24),
    ],
)
def test_a_period_ends_at_the_next_local_midnight_across_dst(period: Period, start: str, hours: int) -> None:
    zone = "America/New_York"  # 2026: forward on 8 March, back on 1 November
    began = datetime.fromisoformat(start).replace(tzinfo=ZoneInfo(zone)).timestamp()
    assert period_end(period, start, zone) == began + hours * 3600


def test_the_same_instant_in_any_offset_gives_the_same_start() -> None:
    shifted = LATE_THURSDAY.astimezone(timezone(timedelta(hours=-7)))
    assert period_start("week", shifted) == period_start("week", LATE_THURSDAY)


def test_a_naive_moment_is_refused() -> None:
    with pytest.raises(ValueError, match="needs a timezone"):
        period_start("day", datetime(2026, 12, 17))


def test_an_unknown_period_is_refused() -> None:
    with pytest.raises(ValueError, match="unknown period"):
        period_start("year", LATE_THURSDAY)  # type: ignore[arg-type]
