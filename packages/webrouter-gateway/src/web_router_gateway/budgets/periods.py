"""Where a budget period starts and ends: day, ISO week (from Monday) or month in a time zone, or the whole lifetime.

The result is the ``period_start`` text of a budget window, so every caller that opens or reads a
window must derive it here: the admin reading spend and the data path reserving it see the same row.
"""

from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime, time, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

Period = Literal["day", "week", "month", "lifetime"]
PERIODS: tuple[Period, ...] = ("day", "week", "month", "lifetime")
LIFETIME_START = "1970-01-01T00:00:00+00:00"  # one window for good, whatever the time zone
MSG_NAIVE = "the moment needs a timezone"
MSG_UNKNOWN_PERIOD = "unknown period {period!r}"


def period_start(period: Period, now: datetime, timezone: str = "UTC") -> str:
    """The first instant of the period holding ``now``, in ``timezone``, as ISO 8601 text."""
    if now.tzinfo is None:
        raise ValueError(MSG_NAIVE)
    if period == "lifetime":
        return LIFETIME_START
    local = now.astimezone(ZoneInfo(timezone))
    # fold=0: where a DST change repeats midnight, both passes belong to the day that began at the first.
    start = local.replace(hour=0, minute=0, second=0, microsecond=0, fold=0)
    if period == "week":
        start -= timedelta(days=start.weekday())
    elif period == "month":
        start = start.replace(day=1)
    elif period != "day":
        raise ValueError(MSG_UNKNOWN_PERIOD.format(period=period))
    # ZoneInfo takes the offset from the wall-clock time, so a DST change since the start is honoured.
    return start.isoformat()


def period_end(period: Period, start: str, timezone: str = "UTC") -> int | None:
    """Unix seconds when the period from ``start`` ends: the next one's local midnight, or never for a lifetime."""
    if period == "lifetime":
        return None
    first = date.fromisoformat(start[:10])
    days = {"day": 1, "week": 7, "month": monthrange(first.year, first.month)[1]}[period]
    return int(datetime.combine(first + timedelta(days=days), time(), ZoneInfo(timezone)).timestamp())
