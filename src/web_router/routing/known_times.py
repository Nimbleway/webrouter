"""Research under a time limit: what is known to fit comes first, and what is known to be too slow never starts.

An effort's time is its measured p90, and most efforts have none. Under a
time limit that is not ``strict``:

- with an effort known to fit on some backend, the call's effort is picked
  among those, as a ``strict`` budget picks it (:mod:`.params`), and ``auto``
  tries the backends known to fit first (:mod:`.cost_order`);
- a backend is too slow when its time at the call's effort is over the limit,
  or, with no known time there, when its quickest known effort is
  (:func:`least_p90`): it is passed over, and named with that time;
- a backend with no known time runs after those known to fit.

A ``strict`` budget skips every unknown time by itself, and the other methods
keep a backend of unknown time in its place.
"""

from __future__ import annotations

from collections.abc import Sequence

from web_router.constants_budget import OVER_TIME, QUICKEST_OVER_TIME
from web_router.routing.attempts import Attempt
from web_router.routing.contract import Budget
from web_router.routing.effort_table import RESEARCH
from web_router.routing.params import known_times
from web_router.routing.pricing import attempt_p90
from web_router.types import NormalizedRequest, ResearchRequest


def least_p90(attempt: Attempt) -> float | None:
    """The least time research as ``attempt`` is known to take: its p90 at the effort it sets, else at the quickest
    known effort of its backend for the request. ``None`` for another method, and when no time is known."""
    request = attempt.request
    if not isinstance(request, ResearchRequest) or request.provider_options:
        return None
    p90 = attempt_p90(attempt) if request.effort else None
    return p90 or min(known_times(attempt.provider, request).values(), default=None)


def too_slow(least: float | None, p90: float | None, limit: float | None) -> str | None:
    """Why research that takes at least ``least`` (:func:`least_p90`) is over ``limit``, or ``None``: its own ``p90``
    is, or its quickest effort's. A limit already used up says nothing here."""
    if least is None or limit is None or not 0 < limit < least:
        return None
    return OVER_TIME if least == p90 else QUICKEST_OVER_TIME


def known_first(names: Sequence[str], request: NormalizedRequest, budget: Budget | None) -> list[str]:
    """``names`` with the backends known to be within ``budget``'s time limit for ``request`` first: research's,
    on a budget that is not ``strict``."""
    limit = None if budget is None or budget.strict else budget.time_limit_s
    if limit is None or not isinstance(request, ResearchRequest):
        return list(names)
    p90 = {name: attempt_p90(Attempt(tool=RESEARCH, provider=name, request=request)) for name in names}
    return sorted(names, key=lambda name: (known := p90[name]) is None or known > limit)
