"""Research under a time limit: a backend too slow for it never starts, and leaves the call to the others.

A backend is too slow when its known time at the call's effort is over the limit. Where that effort has no known time,
or the call names none, its quickest known effort decides: Nimble low 58.4 s, Parallel high 43.1 s, Linkup low
283.2 s. Nobody knows how long Perplexity, You.com or Diffbot takes, so they run after every backend known to fit.
The times are those of ``test_research_known_times.py``, and nothing is sent here either.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest

from tests.budget.test_research_known_times import (
    CHAINS,
    EVERY_TYPED_WAY,
    EVERY_WAY,
    FIVE,
    RECORDS,
    THREE,
    Run,
    Starts,
    numbers,
    starts_fixture,  # noqa: F401  (fixture)
)
from tests.candidates_helpers import Shown
from tests.routing_helpers import Ranker
from web_router import AsyncWebRouter, Budget, OptimizeForRouter, WebRouter
from web_router.exceptions import MissingParameterError, ProviderError
from web_router.exceptions_budget import BudgetExceededError
from web_router.types import ResearchRequest


def _at(effort: str | None) -> dict[str, Any]:
    """The options of a call at ``effort``; none when the call names no effort."""
    return {} if effort is None else {"effort": effort}


# -- The backends of unknown time run ------------------------------------------


@EVERY_WAY
@pytest.mark.parametrize(
    ("keys", "limit", "started"),
    [
        (THREE, 30, "perplexity"),
        (FIVE, 30, "perplexity"),
        (("nimble", "perplexity"), 30, "perplexity"),
        (("nimble", "diffbot"), 30, "diffbot"),
        (("linkup", "perplexity"), 60, "perplexity"),
        (("linkup", "you"), 60, "you"),
    ],
)
def test_a_backend_of_unknown_time_runs_where_every_known_one_is_too_slow(
    starts: Starts, way: Callable[..., None], keys: tuple[str, ...], limit: float, started: str
) -> None:
    starts.keyed(*keys)
    way(Budget(time_limit_s=limit))
    assert starts.log == [(started, None)]


@EVERY_TYPED_WAY
@pytest.mark.parametrize("effort", [None, "low", "medium", "high", "max"])
def test_at_30_seconds_perplexity_runs_at_the_effort_asked(
    starts: Starts, way: Callable[..., None], effort: str | None
) -> None:
    starts.keyed(*THREE)
    way(Budget(time_limit_s=30), **_at(effort))
    assert starts.log == [("perplexity", effort)]


# -- A backend too slow is no fallback either ----------------------------------


@EVERY_WAY
@pytest.mark.parametrize(
    ("keys", "limit", "started"),
    [
        (THREE, 30, [("perplexity", None)]),
        (FIVE, 30, [("perplexity", None), ("you", None)]),
        # Nimble low takes 58.376 s.
        (("nimble", "perplexity"), 58, [("perplexity", None)]),
        (("nimble", "perplexity"), 59, [("nimble", "low"), ("perplexity", "low")]),
    ],
    ids=["three", "five", "just_too_slow", "just_in_time"],
)
def test_when_every_start_fails_none_too_slow_is_tried(
    starts: Starts, way: Callable[..., None], keys: tuple[str, ...], limit: float, started: list[Run]
) -> None:
    starts.keyed(*keys)
    starts.refusing.update(keys)
    with pytest.raises(ProviderError):
        way(Budget(time_limit_s=limit))
    assert starts.log == started


@EVERY_TYPED_WAY
@pytest.mark.parametrize(
    ("keys", "limit", "effort", "started"),
    [
        (FIVE, 30, "low", ["perplexity", "you"]),
        (FIVE, 30, "medium", ["perplexity", "you"]),
        (FIVE, 30, "high", ["perplexity", "you"]),
        (FIVE, 30, "max", ["perplexity", "you"]),
        (FIVE, 60, "medium", ["perplexity", "you"]),
        (FIVE, 60, "high", ["parallel", "perplexity", "you"]),
        # Nobody knows how long Nimble takes at max: its quickest, 58.4 s, is within 60 s. Linkup's is not.
        (FIVE, 60, "max", ["parallel", "nimble", "perplexity", "you"]),
        (THREE, 60, "max", ["parallel", "nimble", "perplexity"]),
        (("nimble", "perplexity"), 10, "max", ["perplexity"]),
        # Nor how long Linkup takes at high: its quickest, 283.16 s, decides.
        (("perplexity", "linkup"), 283, "high", ["perplexity"]),
        (("perplexity", "linkup"), 284, "high", ["perplexity", "linkup"]),
        (FIVE, 300, "high", ["nimble", "parallel", "perplexity", "linkup", "you"]),
    ],
)
def test_at_an_effort_the_caller_names_none_too_slow_is_tried_either(
    starts: Starts, way: Callable[..., None], keys: tuple[str, ...], limit: float, effort: str, started: list[str]
) -> None:
    starts.keyed(*keys)
    starts.refusing.update(keys)
    with pytest.raises(ProviderError):
        way(Budget(time_limit_s=limit), effort=effort)
    assert starts.log == [(name, effort) for name in started]


@CHAINS
@pytest.mark.parametrize(
    ("chain", "limit", "started"),
    [
        (("linkup", "perplexity"), 60, [("perplexity", None)]),
        (("nimble", "perplexity"), 30, [("perplexity", None)]),
        (("you", "nimble", "perplexity"), 30, [("you", None), ("perplexity", None)]),
        (("linkup", "perplexity", "nimble"), 60, [("perplexity", "low"), ("nimble", "low")]),
    ],
)
def test_a_chain_the_caller_set_passes_over_a_backend_too_slow(
    starts: Starts, chained: Callable[..., None], chain: tuple[str, ...], limit: float, started: list[Run]
) -> None:
    starts.keyed(*FIVE)
    starts.refusing.update(chain)
    with pytest.raises(ProviderError):
        chained(chain, Budget(time_limit_s=limit))
    assert starts.log == started


# -- A backend the caller names ------------------------------------------------


@EVERY_TYPED_WAY
@pytest.mark.parametrize(
    ("provider", "limit", "options"),
    [
        ("nimble", 60, {"effort": "max"}),
        ("nimble", 140, {"effort": "max", **RECORDS}),  # an enrichment is refused at low: medium's 135.7 s decides
        ("linkup", 300, {"effort": "high"}),
        ("parallel", 60, {"effort": "max"}),
        ("perplexity", 30, {"effort": "high"}),
        ("you", 30, {"effort": "low"}),
    ],
    ids=["nimble_max", "nimble_max_enrichment", "linkup_high", "parallel_max", "perplexity_high", "you_low"],
)
def test_a_named_backend_not_too_slow_runs_at_the_effort_asked(
    starts: Starts, way: Callable[..., None], provider: str, limit: float, options: dict[str, Any]
) -> None:
    starts.keyed(*FIVE)
    way(Budget(time_limit_s=limit), provider=provider, **options)
    assert starts.log == [(provider, options["effort"])]


@EVERY_TYPED_WAY
@pytest.mark.parametrize("limit", [30, 60, 120])
def test_an_enrichment_too_slow_for_the_limit_is_refused_for_its_time_before_its_missing_schema(
    starts: Starts, way: Callable[..., None], limit: float
) -> None:
    """The order Parallel's own enrichment is refused in: Nimble's default level has a measured time too."""
    starts.keyed("nimble")
    with pytest.raises(BudgetExceededError, match="p90"):
        way(Budget(time_limit_s=limit), provider="nimble", records=RECORDS["records"])
    assert starts.log == []


@EVERY_TYPED_WAY
@pytest.mark.parametrize("limit", [200])
def test_an_enrichment_without_its_schema_gets_the_error_that_names_the_schema(
    starts: Starts, way: Callable[..., None], limit: float
) -> None:
    starts.keyed("nimble")
    with pytest.raises(MissingParameterError, match="output_schema"):
        way(Budget(time_limit_s=limit), provider="nimble", records=RECORDS["records"])
    assert starts.log == []


# -- What a router, a plan and an estimate are offered -------------------------


def _routed(router: Any, asynchronous: bool, limit: float, effort: str | None) -> None:
    """A research call through ``router``, the caller's own."""
    budget = Budget(time_limit_s=limit)
    if asynchronous:
        asyncio.run(AsyncWebRouter(router=router).research("q", budget=budget, **_at(effort)))
    else:
        WebRouter(router=router).research("q", budget=budget, **_at(effort))


MODES = pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])


@MODES
@pytest.mark.parametrize(
    ("keys", "limit", "effort", "offered"),
    [
        (THREE, 30, None, ["perplexity"]),
        (FIVE, 30, None, ["perplexity", "you"]),
        (FIVE, 30, "low", ["perplexity", "you"]),
        (FIVE, 30, "high", ["perplexity", "you"]),
        (FIVE, 60, "medium", ["perplexity", "you"]),
        (FIVE, 60, "max", ["nimble", "parallel", "perplexity", "you"]),
    ],
)
def test_the_callers_own_router_is_offered_no_backend_too_slow(
    starts: Starts, asynchronous: bool, keys: tuple[str, ...], limit: float, effort: str | None, offered: list[str]
) -> None:
    starts.keyed(*keys)
    router = Shown()
    _routed(router, asynchronous, limit, effort)
    assert sorted(router.ids) == [f"research:{name}" for name in offered]


@MODES
@pytest.mark.parametrize(
    ("limit", "effort", "started"),
    [
        (30, None, ["you", "perplexity"]),
        (30, "high", ["you", "perplexity"]),
        (60, "max", ["nimble", "you", "parallel", "perplexity"]),
    ],
)
def test_a_router_that_ranks_a_backend_too_slow_first_does_not_start_it(
    starts: Starts, asynchronous: bool, limit: float, effort: str | None, started: list[str]
) -> None:
    starts.keyed(*FIVE)
    starts.refusing.update(FIVE)
    with pytest.raises(ProviderError):
        _routed(Ranker("linkup", "nimble", "you", "parallel", "perplexity"), asynchronous, limit, effort)
    assert starts.log == [(name, effort) for name in started]


@pytest.mark.parametrize("goal", ["balanced", "cost", "speed", "quality"])
def test_the_optimize_for_router_starts_none_too_slow(starts: Starts, goal: Any) -> None:
    starts.keyed(*FIVE)
    starts.refusing.update(FIVE)
    with pytest.raises(ProviderError):
        _routed(OptimizeForRouter(goal), False, 30, None)
    assert starts.log == [("perplexity", None), ("you", None)]


@pytest.mark.parametrize(
    ("keys", "limit", "offered", "times"),
    [
        (THREE, 30, ["perplexity"], {"nimble": 58.4, "parallel": 43.1}),
        (FIVE, 30, ["perplexity", "you"], {"nimble": 58.4, "parallel": 43.1, "linkup": 283.2}),
        (("linkup", "perplexity"), 60, ["perplexity"], {"linkup": 283.2}),
    ],
)
def test_a_plan_and_an_estimate_offer_the_rest_and_the_plan_says_why_not_the_others(
    starts: Starts, keys: tuple[str, ...], limit: float, offered: list[str], times: dict[str, float]
) -> None:
    starts.keyed(*keys)
    budget = Budget(time_limit_s=limit)
    ids = [f"research:{name}" for name in offered]
    for plan in (
        WebRouter().plan("q", tool="research", budget=budget),
        asyncio.run(AsyncWebRouter().plan("q", tool="research", budget=budget)),
    ):
        assert plan.decision.merged == ids
        assert dict(plan.params) == {"query": "q"}, "no effort is known to fit, so none is set"
        dropped = plan.decision.dropped or {}
        assert set(dropped) == {f"research:{name}" for name in times}
        for name, seconds in times.items():
            assert seconds in {round(number, 1) for number in numbers(dropped[f"research:{name}"])}
    estimate = WebRouter().estimate(ResearchRequest(query="q"), budget=budget)
    assert [candidate.id for candidate in estimate.candidates] == ids
