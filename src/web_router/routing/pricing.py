"""What one attempt is estimated to cost and take: the one pricing rule every routing part reads.

The ledger charges by it, the candidate builder prices
candidates by it, the effort mapping fits efforts by it, and the merge rule
checks a router's ``search_depth`` by it, so a candidate is never priced one
way when offered and another when run.

- **Cost** is the override the price snapshot in force sets (:mod:`.price_snapshot`), else the price list's
  estimate for (provider, method, mode); for a row billed by tokens, at its default mode, the mean cost per call the
  benchmark behind the method's ``auto`` order measured (``data/chains.json``).
  Where the list has no price, the attached router's ``measured_costs`` for
  the same (method, provider, mode) prices it, for that router's calls only.
  It is unknown -- ``None`` -- when the list has no price (no row, ``unknown``,
  or billed by tokens and unmeasured), when the row is only a floor with charges billed on top
  (``estimate_is_floor``), when the request carries ``provider_options``,
  which can change the mode the vendor bills, or a search ``effort`` other
  than ``medium`` (which sends nothing), whose tier the list does not key, and when a search asks for more
  results than the row's price assumes (``results_assumed``), where each
  result is charged. An extract is charged per URL, and a browser session
  per minute of its lifetime (``timeout``), rounded up to whole minutes as
  vendors bill: unknown without one, and unknown with any option that can
  turn on an extra billed apart -- a proxy, stealth, CAPTCHA solving, a
  profile -- unless the backend is free.
- **p90** is the price list's measured latency; for research, the effort
  table's measured p90 for the effort first (the backend's default when none
  is set), then the price list's. Unknown otherwise, and with
  ``provider_options`` or a search ``effort`` past ``medium``, which change the mode that runs.
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from types import MappingProxyType

from web_router import prices
from web_router.constants_budget import (
    BROWSER_UNBILLED_OPTIONS,
    COST_TOLERANCE_USD,
    FIT_REASONS,
    OVER_COST,
    OVER_TIME,
    SECONDS_PER_MINUTE,
    UNKNOWN_P90,
    UNKNOWN_PRICE,
    UNPRICED_DENIED,
    UNPRICED_DENY,
)
from web_router.constants_modes import PART_SEP
from web_router.exceptions_typed import InvalidParameterError
from web_router.modes import split_mode
from web_router.prices_modes import declared
from web_router.providers._pinning import pinned_mode, split_pin
from web_router.routing.attempts import Attempt
from web_router.routing.contract import Budget
from web_router.routing.effort_table import RESEARCH, effort_p90
from web_router.routing.price_snapshot import PriceSnapshot, snapshot_in_force
from web_router.types import BrowserRequest, ExtractRequest, ResearchRequest, SearchRequest


def cost_key(cost: float | None) -> tuple[bool, float]:
    """An estimate as a sort key, the one every cost order uses: known before unknown, then cheapest, $0 first."""
    return cost is None, cost or 0.0


def over_cost(cost: float, left: float) -> bool:
    """Whether an estimate of ``cost`` dollars does not fit ``left``: the one comparison, with a float's tolerance."""
    return cost > left + COST_TOLERANCE_USD


def misfit(
    cost: float | None,
    p90: float | None,
    cost_left: float | None,
    time_left: float | None,
    strict: bool,
    deny: bool = False,
) -> str | None:
    """Why an estimate of ``cost`` dollars and ``p90`` seconds does not fit what is left, as a code; ``None`` fits.

    The one fit rule: an unknown price never fits when ``deny``; ``cost_left`` of ``None`` caps no cost, and under a
    cap an unknown price never fits; ``time_left`` of ``None`` caps no time, and under a cap an unknown p90 fits
    unless ``strict``. ``cost`` is :func:`charged`: the budget's ``unpriced`` estimate applied.
    """
    if cost is None and deny:
        return UNPRICED_DENIED
    if cost_left is not None:
        if cost is None:
            return UNKNOWN_PRICE
        if over_cost(cost, cost_left):
            return OVER_COST
    if time_left is not None:
        if p90 is None:
            return UNKNOWN_P90 if strict else None
        if p90 > time_left:
            return OVER_TIME
    return None


def charged(cost: float | None, budget: Budget) -> float | None:
    """``cost``, or for an unknown one the flat estimate ``budget.unpriced`` sets; else it stays unknown."""
    flat = budget.unpriced
    return float(flat) if cost is None and isinstance(flat, int | float) else cost


def fit_reason(attempt: Attempt, budget: Budget, what: str) -> str | None:
    """Why ``attempt`` does not fit ``budget``, worded with ``what`` naming it; ``None`` when it fits.

    Priced by the attempt rule -- the whole request, its effort, depth, result count and URLs -- and judged
    by :func:`misfit`: the one check a router's option and a mapped effort are held to.
    """
    deny = budget.unpriced == UNPRICED_DENY
    cost = None if budget.max_cost_usd is None and not deny else charged(attempt_cost(attempt), budget)  # under a cap
    p90 = None if budget.time_limit_s is None else attempt_p90(attempt)
    code = misfit(cost, p90, budget.max_cost_usd, budget.time_limit_s, budget.strict, deny)
    if code is None:
        return None
    cap = budget.time_limit_s if code == OVER_TIME else budget.max_cost_usd  # each wording names its own cap
    return FIT_REASONS[code].format(what=what, cost=cost, cap=cap, p90=p90)


def mode_p90(provider: str, tool: str, mode: str | None) -> float | None:
    """The measured p90 seconds of ``tool`` on ``provider`` at ``mode``, or ``None`` when unmeasured."""
    if tool == RESEARCH:
        return effort_p90(provider, mode)
    prior = prices.estimate_latency(provider, tool, mode)
    return None if prior is None else prior[1]


def attempt_mode(attempt: Attempt) -> str | None:
    """The price list's mode for ``attempt``: a search's pinned mode, else its depth; a research run's effort; any
    other request's pinned mode (an extract, an answer, a browse task), when it has one."""
    request = attempt.request
    if isinstance(request, SearchRequest):
        from web_router.providers._index import index_depth  # the providers import the routing package

        return request.mode or request.search_depth or index_depth(split_pin(attempt.provider)[0], request.index)
    if isinstance(request, ResearchRequest):
        return request.effort
    return getattr(request, "mode", None)


def priced_as(attempt: Attempt) -> tuple[str, str | None]:
    """The backend and mode ``attempt`` is priced at: a chain entry's pinned mode (``exa:exa-instant``) joins its."""
    provider, pinned = split_pin(attempt.provider)
    mode = attempt_mode(attempt)
    if not pinned or getattr(attempt.request, "mode", None):
        return provider, mode
    try:
        found = split_mode(provider, pinned.split(PART_SEP), declared(provider, attempt.tool))
    except InvalidParameterError:
        return provider, pinned  # a part the price list does not name: unpriced
    return provider, pinned_mode(found, mode)


MeasuredCosts = Mapping[tuple[str, str, str | None], float]
"""A router's ``measured_costs``: US dollars by ``(method, backend, mode)``, in the price list's own unit."""

_MEASURED: ContextVar[MeasuredCosts] = ContextVar("web_router_measured_costs", default=MappingProxyType({}))


@contextmanager
def measured_costs(costs: MeasuredCosts) -> Iterator[None]:
    """Price the block's attempts with ``costs`` wherever the price list has no price: the attached router's
    ``measured_costs``, in force only for that router's calls: ``plan()``, ``run()`` and the method calls it routes."""
    token = _MEASURED.set(costs)
    try:
        yield
    finally:
        _MEASURED.reset(token)


def measured_costs_in_force() -> MeasuredCosts:
    """The measured costs in force here: what :func:`measured_costs` set for the enclosing block, or none."""
    return _MEASURED.get()


def attempt_cost(attempt: Attempt, snapshot: PriceSnapshot | None = None) -> float | None:
    """The estimated price of ``attempt`` in US dollars by ``snapshot`` (else the one in force,
    :mod:`.price_snapshot`), or ``None`` when it cannot be known before the call. With neither an override nor a
    list price, the attached router's measured cost for the (method, backend, mode) is used (:func:`measured_costs`).
    """
    if _unpriced_mode(attempt) or _more_results_than_priced(attempt):
        return None
    provider, mode = priced_as(attempt)
    if (cost := (snapshot or snapshot_in_force()).listed(attempt.tool, provider, mode)) is None:
        cost = _MEASURED.get().get((attempt.tool, provider, mode))
    if cost is not None and isinstance(attempt.request, ExtractRequest):
        return cost * len(attempt.request.urls)
    if cost and isinstance(attempt.request, BrowserRequest):
        lifetime = attempt.request.timeout
        if lifetime is None or attempt.request.specified_parameters() - BROWSER_UNBILLED_OPTIONS:
            return None
        return cost * math.ceil(lifetime / SECONDS_PER_MINUTE)
    return cost


def _unpriced_mode(attempt: Attempt) -> bool:
    """``provider_options``, or a search ``effort`` that picks a vendor tier: either can change the mode billed."""
    request = attempt.request
    return bool(request.provider_options) or (
        isinstance(request, SearchRequest) and request.effort not in (None, "medium")
    )


def _more_results_than_priced(attempt: Attempt) -> bool:
    """A search asking for more results than its row's price assumes, where each result is charged: unpriced."""
    request = attempt.request
    if not isinstance(request, SearchRequest) or request.max_results is None:
        return False
    provider, mode = priced_as(attempt)
    row = prices.price(provider, attempt.tool, mode)
    assumed = None if row is None else row.results_assumed
    return assumed is not None and request.max_results > assumed


def attempt_p90(attempt: Attempt) -> float | None:
    """The measured p90 seconds of ``attempt``, or ``None`` when unmeasured or ``provider_options`` may change it."""
    if _unpriced_mode(attempt):
        return None
    provider, mode = priced_as(attempt)
    return mode_p90(provider, attempt.tool, mode)


def usd(value: float) -> str:
    """Dollars as the price list states them, never rounded to cents: ``$0.025``, ``$0.0011``, ``$1.00``."""
    whole, _, cents = f"{value:.6f}".rstrip("0").partition(".")
    return f"${whole}.{cents.ljust(2, '0')}"
