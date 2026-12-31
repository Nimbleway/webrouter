"""What one attempt is estimated to cost and take: the one pricing rule every routing part reads.

The ledger charges by it, the candidate builder prices
candidates by it, the effort mapping fits efforts by it, and the merge rule
checks a router's ``search_depth`` by it, so a candidate is never priced one
way when offered and another when run.

- **Cost** is the override the price snapshot in force sets (:mod:`.price_snapshot`), else the price list's
  estimate for (provider, method, mode); for a row billed by tokens, at its default mode, the mean cost per call the
  benchmark behind the method's ``auto`` order measured (``data/chains.json``).
  Where the list has no price, the attached router's ``measured_costs`` for the same (method, provider, mode), or
  for the mode it is billed as, prices it, for that router's calls only. It is unknown -- ``None`` -- when the list
  has no price (no row, ``unknown``, or billed by tokens and unmeasured), when the row is only a floor with charges
  billed on top (``estimate_is_floor``), when the request carries ``provider_options``,
  which can change the mode the vendor bills, and when a search asks for more
  results than the row's price assumes (``results_assumed``), where each
  result is charged. A search ``effort`` is priced at the tier the backend sends for it
  (:mod:`.effort_tiers`), unknown beside a pinned mode. An extract is charged per URL, and a browser session
  per minute of its lifetime (``timeout``), rounded up to whole minutes as
  vendors bill, with the row's fee for opening it (``session_usd``) and what
  each minute may spend on what is billed by use (``allowance_usd``): unknown
  without a lifetime, and unknown with any option that can
  turn on an extra billed apart -- a proxy, stealth, CAPTCHA solving, a
  profile -- unless the backend is free. CAPTCHA solving is unknown on a free
  backend too, whose solver bills each solve.
- **p90** is the price list's measured latency; for research, the effort
  table's measured p90 for the effort first (the backend's default when none
  is set), then the price list's. Unknown otherwise, and with
  ``provider_options``, which change the mode that runs.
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
)
from web_router.constants_modes import PART_SEP
from web_router.exceptions_typed import InvalidParameterError
from web_router.modes import split_mode
from web_router.prices_modes import declared, price_modes, same_price_mode
from web_router.providers._pinning import pinned_mode, split_pin
from web_router.routing.attempts import Attempt
from web_router.routing.budget_rules import charged, refused
from web_router.routing.contract import Budget
from web_router.routing.effort_table import RESEARCH, effort_p90
from web_router.routing.effort_tiers import picks_unknown_tier, search_mode
from web_router.routing.price_snapshot import PriceSnapshot, snapshot_in_force
from web_router.types import BrowserRequest, ExtractRequest, ResearchRequest, SearchRequest


def cost_key(cost: float | None) -> tuple[bool, float]:
    """An estimate as a sort key, the one every cost order uses: known before unknown, then cheapest, $0 first."""
    return cost is None, cost or 0.0


def over_cost(cost: float, left: float) -> bool:
    """Whether an estimate of ``cost`` dollars does not fit ``left``: the one comparison, with a float's tolerance."""
    return cost > left + COST_TOLERANCE_USD


def misfit(
    cost: float | None, p90: float | None, cost_left: float | None, time_left: float | None, strict: bool
) -> str | None:
    """Why an estimate of ``cost`` dollars and ``p90`` seconds does not fit what is left, as a code; ``None`` fits.

    The one fit rule: ``cost_left`` of ``None`` caps no cost, and under a cap an unknown price never fits;
    ``time_left`` of ``None`` caps no time, and under a cap an unknown p90 fits unless ``strict``.
    """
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


def fit_reason(attempt: Attempt, budget: Budget, what: str) -> str | None:
    """Why ``attempt`` does not fit ``budget``, worded with ``what`` naming it; ``None`` when it fits.

    Priced by the attempt rule -- the whole request, its effort, depth, result count and URLs -- and judged
    by :func:`misfit`: the one check a router's option and a mapped effort are held to.
    """
    cost = None if budget.max_cost_usd is None and budget.unpriced is None else charged(attempt_cost(attempt), budget)
    p90 = None if budget.time_limit_s is None else attempt_p90(attempt)
    code = refused(cost, budget) or misfit(cost, p90, budget.max_cost_usd, budget.time_limit_s, budget.strict)
    cap = budget.time_limit_s if code == OVER_TIME else budget.max_cost_usd  # each wording names its own cap
    return None if code is None else FIT_REASONS[code].format(what=what, cost=cost, cap=cap, p90=p90)


def mode_p90(provider: str, tool: str, mode: str | None) -> float | None:
    """The measured p90 seconds of ``tool`` on ``provider`` at ``mode``, or ``None`` when unmeasured."""
    if tool == RESEARCH:
        return effort_p90(provider, mode)
    prior = prices.estimate_latency(provider, tool, mode)
    return None if prior is None else prior[1]


def attempt_mode(attempt: Attempt) -> str | None:
    """The price list's mode for ``attempt``: a search's pinned mode, else its effort's tier and its depth; a
    research run's effort; any other request's pinned mode (an extract, an answer, a browse task), when it has one."""
    request = attempt.request
    if isinstance(request, SearchRequest):
        from web_router.providers._index import index_depth  # the providers import the routing package

        provider = split_pin(attempt.provider)[0]
        depth = request.search_depth or index_depth(provider, request.index)
        return request.mode or search_mode(provider, request.effort, depth)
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
    list price, the attached router's :func:`measured_costs` price it: for its mode, else for the mode it is billed as.
    """
    if _unpriced_mode(attempt) or _more_results_than_priced(attempt):
        return None
    provider, mode = priced_as(attempt)
    if (cost := (snapshot or snapshot_in_force()).listed(attempt.tool, provider, mode)) is None:
        costs, modes = _MEASURED.get(), price_modes(provider, attempt.tool, mode)
        cost = next((costs[key] for each in modes if (key := (attempt.tool, provider, each)) in costs), None)
    if cost is not None and isinstance(attempt.request, ExtractRequest):
        return cost * len(attempt.request.urls)
    if isinstance(attempt.request, BrowserRequest) and attempt.request.solve_captchas:
        return None  # each solve is billed, on ``local`` too, where the browser itself is free
    if cost is not None and isinstance(attempt.request, BrowserRequest):
        return _session_cost(cost, prices.price(provider, attempt.tool, mode), attempt.request)
    return cost


def _session_cost(minute: float, row: prices.Price | None, request: BrowserRequest) -> float | None:
    """What the session ``request`` opens costs at ``minute`` dollars a minute, with ``row``'s fee and allowance.

    Free with none of the three, whatever its options. Otherwise unknown with no lifetime, and with an option
    that can turn on an extra billed apart. ``minute`` is the price snapshot's: an override is a price in the
    list's unit, so it replaces the rate by the minute and nothing else. The fee and the allowance are the list's
    own, which is one file for every snapshot, so an estimate, a hold and a charge read the same two.
    """
    opening, allowance = (0.0, 0.0) if row is None else (row.session_usd or 0.0, row.allowance_usd or 0.0)
    if not (minute or opening or allowance):
        return minute
    if request.timeout is None or request.specified_parameters() - BROWSER_UNBILLED_OPTIONS:
        return None
    return opening + (minute + allowance) * math.ceil(request.timeout / SECONDS_PER_MINUTE)


def _unpriced_mode(attempt: Attempt) -> bool:
    """``provider_options``, or an ``effort`` whose tier is not known: either can change the mode billed."""
    return bool(attempt.request.provider_options) or picks_unknown_tier(attempt.provider, attempt.request)


def _more_results_than_priced(attempt: Attempt) -> bool:
    """A search asking for more results than its row's price assumes, where each result is charged: unpriced."""
    request = attempt.request
    if not isinstance(request, SearchRequest) or request.max_results is None:
        return False
    provider, mode = priced_as(attempt)
    row = prices.price(provider, attempt.tool, same_price_mode(provider, attempt.tool, mode))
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
