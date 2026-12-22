"""Where a budget period starts: day, ISO week (from Monday) or month, in the deployment's time zone.

The result is the ``period_start`` text of a budget window, so every caller that opens or reads a
window must derive it here: the admin reading spend and the data path reserving it see the same row.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Literal
from zoneinfo import ZoneInfo

Period = Literal["day", "week", "month"]
PERIODS: tuple[Period, ...] = ("day", "week", "month")
MSG_NAIVE = "the moment needs a timezone"
MSG_UNKNOWN_PERIOD = "unknown period {period!r}"


def period_start(period: Period, now: datetime, timezone: str = "UTC") -> str:
    """The first instant of the period holding ``now``, in ``timezone``, as ISO 8601 text."""
    if now.tzinfo is None:
        raise ValueError(MSG_NAIVE)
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
