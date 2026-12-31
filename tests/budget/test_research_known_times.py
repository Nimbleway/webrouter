"""Research under a time limit: an effort whose time is known to fit runs before one whose time nobody knows.

A backend's time at an effort is its p90 in the shipped table (``data/efforts.json``): Nimble low 58.4 s, medium
135.7 s, high 180.7 s; Parallel low 43.2 s, medium 73.9 s, high 43.1 s, max 43.3 s; Linkup low 283.2 s; every other
one is unknown. A backend too slow for the limit never starts, and the call is refused when every backend is. Offline:
every backend's start is replaced, and the log holds which was started, at which effort. ``test_research_too_slow.py``
holds what a too slow backend leaves to the others, and ``test_research_known_times_unchanged.py`` what stays.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Sequence
from typing import Any

import httpx
import pytest

from tests.candidates_helpers import clear_keys, set_keys
from web_router import AsyncWebRouter, Budget, BudgetExceededError, WebRouter
from web_router.exceptions import ProviderError
from web_router.providers.auto import AutoResearchProvider
from web_router.registry import get_research_provider_class
from web_router.types import ResearchProgress, ResearchRequest, ResearchResponse

THREE = ("nimble", "parallel", "perplexity")
FIVE = (*THREE, "linkup", "you")
Run = tuple[str, str | None]
"""A backend that was started, and the effort it was sent."""

RECORDS: dict[str, Any] = {"records": [{"name": "a"}], "output_schema": {"type": "object"}}
"""An enrichment: Nimble alone takes it, and not at low."""


class Starts:
    """The research backends with their start replaced: which were started, and which refuse."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.log: list[Run] = []
        self.refusing: set[str] = set()
        """Backends that answer 429: nothing was started, so ``auto`` moves on to the next."""
        self._patch = clear_keys(monkeypatch)
        for name in (*FIVE, "diffbot"):
            self._replace(name)

    def keyed(self, *names: str) -> None:
        set_keys(self._patch, *names)

    def _replace(self, name: str) -> None:
        def start(_backend: Any, request: ResearchRequest) -> ResearchProgress:
            self.log.append((name, request.effort))
            if name in self.refusing:
                sent = httpx.Request("POST", "https://research.example.test")
                refused = httpx.HTTPStatusError("429", request=sent, response=httpx.Response(429, request=sent))
                raise ProviderError(name, "rate limited", original=refused)
            answer = ResearchResponse(provider=name, query=request.query, answer="a")
            return ResearchProgress(job_id="job-1", state="completed", response=answer)

        async def astart(backend: Any, request: ResearchRequest) -> ResearchProgress:
            return start(backend, request)

        backend = get_research_provider_class(name)
        self._patch.setattr(backend, "_start", start)
        self._patch.setattr(backend, "_astart", astart)


@pytest.fixture(name="starts")
def starts_fixture(monkeypatch: pytest.MonkeyPatch) -> Starts:
    """No backend keyed, and none that sends."""
    return Starts(monkeypatch)


# -- Every way to start a research call ----------------------------------------


def research(budget: Budget, **options: Any) -> None:
    WebRouter().research("q", budget=budget, **options)


def _research_async(budget: Budget, **options: Any) -> None:
    asyncio.run(AsyncWebRouter().research("q", budget=budget, **options))


def _research_shared(budget: Budget, **options: Any) -> None:
    router = WebRouter()
    with router.budget(budget):
        router.research("q", **options)


def _submit(budget: Budget, **options: Any) -> None:
    router = WebRouter()
    with router.budget(budget):
        router.submit_research("q", **options)


def _submit_async(budget: Budget, **options: Any) -> None:
    async def main() -> None:
        router = AsyncWebRouter()
        async with router.budget(budget):
            await router.submit_research("q", **options)

    asyncio.run(main())


def _run(budget: Budget) -> None:
    WebRouter().run("q", tool="research", budget=budget)


def _run_async(budget: Budget) -> None:
    asyncio.run(AsyncWebRouter().run("q", tool="research", budget=budget))


def _run_planned(budget: Budget) -> None:
    router = WebRouter()
    router.run(router.plan("q", tool="research", budget=budget), budget=budget)


TYPED: list[Callable[..., None]] = [research, _research_async, _research_shared, _submit, _submit_async]
"""The ways that take research's own options, such as ``effort``."""
EVERY_WAY = pytest.mark.parametrize(
    "way", [*TYPED, _run, _run_async, _run_planned], ids=lambda way: way.__name__.strip("_")
)
EVERY_TYPED_WAY = pytest.mark.parametrize("way", TYPED, ids=lambda way: way.__name__.strip("_"))


# -- An effort known to fit runs first -----------------------------------------


@EVERY_WAY
@pytest.mark.parametrize(
    ("keys", "limit", "refusing", "started"),
    [
        pytest.param(("perplexity", "linkup"), 300, (), [("linkup", "low")], id="linkup_before_perplexity"),
        pytest.param(
            FIVE,
            60,
            ("nimble", "parallel"),
            [("nimble", "low"), ("parallel", "low"), ("perplexity", "low")],  # linkup's 283.2 s never fits 60
            id="five_at_60_falls_back",
        ),
        pytest.param(
            FIVE,
            300,
            ("nimble", "parallel", "linkup", "perplexity"),
            [("nimble", "low"), ("parallel", "low"), ("linkup", "low"), ("perplexity", "low"), ("you", "low")],
            id="five_at_300_falls_back",
        ),
        pytest.param(
            THREE,
            50,
            ("parallel",),
            [("parallel", "high"), ("perplexity", "high")],  # only Parallel is quick enough, best at high
            id="three_at_50_falls_back",
        ),
    ],
)
def test_the_backends_known_to_fit_run_first_and_the_unknown_ones_after_they_fail(
    starts: Starts,
    way: Callable[..., None],
    keys: tuple[str, ...],
    limit: float,
    refusing: tuple[str, ...],
    started: list[Run],
) -> None:
    starts.keyed(*keys)
    starts.refusing.update(refusing)
    way(Budget(time_limit_s=limit))
    assert starts.log == started


@pytest.mark.parametrize(("limit", "cap"), [(60, None), (120, None), (180, None), (300, None), (600, None), (300, 2.0)])
def test_with_five_backends_nimble_runs_at_low_at_every_limit_it_fits(
    starts: Starts, limit: float, cap: float | None
) -> None:
    starts.keyed(*FIVE)
    research(Budget(time_limit_s=limit, max_cost_usd=cap))
    assert starts.log == [("nimble", "low")]


@EVERY_TYPED_WAY
@pytest.mark.parametrize(
    ("keys", "limit", "effort", "started"),
    [
        (("nimble", "parallel"), 60, "max", ["parallel", "nimble"]),
        (("perplexity", "linkup"), 300, "low", ["linkup", "perplexity"]),
        (THREE, 60, "high", ["parallel", "perplexity"]),  # Nimble high takes 180.7 s
    ],
)
def test_an_effort_the_caller_names_is_kept_and_its_known_times_run_first(
    starts: Starts, way: Callable[..., None], keys: tuple[str, ...], limit: float, effort: str, started: list[str]
) -> None:
    starts.keyed(*keys)
    starts.refusing.update(keys)
    with pytest.raises(ProviderError):
        way(Budget(time_limit_s=limit), effort=effort)
    assert starts.log == [(name, effort) for name in started]


@EVERY_TYPED_WAY
@pytest.mark.parametrize(
    "budget",
    [Budget(time_limit_s=300), Budget(time_limit_s=600), Budget(time_limit_s=300, max_cost_usd=2.0)],
    ids=["300", "600", "300_and_a_cost_cap"],
)
def test_linkup_named_runs_at_low_the_one_effort_known_to_fit(
    starts: Starts, way: Callable[..., None], budget: Budget
) -> None:
    starts.keyed("linkup")
    way(budget, provider="linkup")
    assert starts.log == [("linkup", "low")]


# -- Every backend is too slow: an error, and nothing starts -------------------


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize(
    ("keys", "budget", "options", "times"),
    [
        pytest.param(("nimble",), Budget(time_limit_s=50), {}, {"nimble": 58.4}, id="nimble_alone"),
        pytest.param(("parallel", "linkup"), Budget(time_limit_s=40), {}, {"parallel": 43.1}, id="quickest_at_high"),
        pytest.param(
            ("linkup",), Budget(time_limit_s=60), {"provider": "linkup"}, {"linkup": 283.2}, id="linkup_named"
        ),
        pytest.param(
            ("linkup",),
            Budget(time_limit_s=60, max_cost_usd=2.0),
            {"provider": "linkup"},
            {"linkup": 283.2},
            id="linkup_named_with_a_cost_cap",
        ),
        pytest.param(
            ("nimble", "parallel"),
            Budget(time_limit_s=60),
            {"effort": "medium"},
            {"nimble": 135.7, "parallel": 73.9},
            id="effort_medium",
        ),
        pytest.param(
            ("nimble", "parallel"),
            Budget(time_limit_s=40),
            {"effort": "max"},
            {"nimble": 58.4, "parallel": 43.3},  # nobody knows Nimble's time at max: its quickest, at low, is over 40
            id="effort_max",
        ),
        pytest.param(
            ("nimble",), Budget(time_limit_s=120), {"provider": "nimble", **RECORDS}, {"nimble": 135.7}, id="enrichment"
        ),
    ],
)
def test_when_every_backend_is_too_slow_the_error_names_the_limit_and_each_time(
    starts: Starts, keys: tuple[str, ...], budget: Budget, options: dict[str, Any], times: dict[str, float]
) -> None:
    starts.keyed(*keys)
    with pytest.raises(BudgetExceededError) as raised:
        research(budget, **options)
    assert starts.log == []
    assert budget.time_limit_s in numbers(str(raised.value))
    for name, seconds in times.items():
        assert seconds in numbers(raised.value.skipped[f"research:{name}"])
        assert seconds in numbers(str(raised.value))


@EVERY_WAY
def test_every_way_to_start_research_stops_when_every_backend_is_too_slow(
    starts: Starts, way: Callable[..., None]
) -> None:
    starts.keyed("nimble", "parallel")
    with pytest.raises(BudgetExceededError) as raised:
        way(Budget(time_limit_s=30))
    assert starts.log == []
    for name, seconds in {"nimble": 58.4, "parallel": 43.1}.items():  # a plan may give more decimals: 58.376
        assert seconds in {round(number, 1) for number in numbers(raised.value.skipped[f"research:{name}"])}


def test_a_call_stopped_for_time_charges_the_shared_budget_nothing(starts: Starts) -> None:
    starts.keyed("parallel", "linkup")
    router = WebRouter()
    with router.budget(Budget(time_limit_s=40, max_cost_usd=2.0)) as shared:
        with pytest.raises(BudgetExceededError):
            router.submit_research("q")
        status = shared.status()
    assert starts.log == []
    assert (status.spent_usd, status.reserved_usd) == (0.0, 0.0)


# -- A chain the caller set ----------------------------------------------------


def _by_config(names: tuple[str, ...], budget: Budget) -> None:
    WebRouter(provider_config={"auto": {"chain": list(names)}}).research("q", budget=budget)


def _by_auto(names: tuple[str, ...], budget: Budget) -> None:
    WebRouter().research("q", provider=AutoResearchProvider(chain=[(name, {}) for name in names]), budget=budget)


def _by_config_submitted(names: tuple[str, ...], budget: Budget) -> None:
    router = WebRouter(provider_config={"auto": {"chain": list(names)}})
    with router.budget(budget):
        router.submit_research("q")


CHAINS = pytest.mark.parametrize(
    "chained", [_by_config, _by_auto, _by_config_submitted], ids=lambda way: way.__name__.strip("_")
)


@CHAINS
@pytest.mark.parametrize(("chain", "limit"), [(("perplexity", "linkup"), 300), (("perplexity", "nimble"), 60)])
def test_a_chain_the_caller_set_keeps_its_order_at_the_effort_known_to_fit(
    starts: Starts, chained: Callable[..., None], chain: tuple[str, ...], limit: float
) -> None:
    starts.keyed(*FIVE)
    starts.refusing.add(chain[0])
    chained(chain, Budget(time_limit_s=limit))
    assert starts.log == [(name, "low") for name in chain]


@CHAINS
def test_a_chain_the_caller_set_stops_too_when_every_backend_in_it_is_too_slow(
    starts: Starts, chained: Callable[..., None]
) -> None:
    starts.keyed(*FIVE)
    with pytest.raises(BudgetExceededError) as raised:
        chained(("linkup", "nimble"), Budget(time_limit_s=30))
    assert starts.log == []
    assert 283.2 in numbers(raised.value.skipped["research:linkup"])
    assert 58.4 in numbers(raised.value.skipped["research:nimble"])


# -- What a plan and an estimate say -------------------------------------------


def _ids(names: Sequence[str]) -> list[str]:
    return [f"research:{name}" for name in names]


@pytest.mark.parametrize(
    ("keys", "limit", "order"),
    [
        (("perplexity", "linkup"), 300, ["linkup", "perplexity"]),
        (FIVE, 300, ["nimble", "parallel", "linkup", "perplexity", "you"]),
        (FIVE, 60, ["nimble", "parallel", "perplexity", "you"]),
    ],
)
def test_a_plan_and_an_estimate_give_the_order_and_effort_the_call_runs_at(
    starts: Starts, keys: tuple[str, ...], limit: float, order: list[str]
) -> None:
    starts.keyed(*keys)
    budget = Budget(time_limit_s=limit)
    plan = WebRouter().plan("q", tool="research", budget=budget)
    aplan = asyncio.run(AsyncWebRouter().plan("q", tool="research", budget=budget))
    estimate = WebRouter().estimate(ResearchRequest(query="q"), budget=budget)
    assert plan.decision.merged == aplan.decision.merged == _ids(order)
    assert dict(plan.params) == dict(aplan.params) == {"query": "q", "effort": "low"}
    assert [candidate.id for candidate in estimate.candidates] == _ids(order)


@pytest.mark.parametrize(
    ("limit", "options", "effort", "offered"),
    [
        (30, {}, None, ["perplexity"]),
        (30, {}, "max", ["perplexity"]),
        (60, {}, "medium", ["perplexity"]),
        (60, {}, "max", ["parallel", "nimble", "perplexity"]),
        (60, {"provider": "linkup"}, None, []),
        (60, {"provider": "linkup"}, "high", []),
        (30, {"provider": "nimble"}, None, []),
    ],
)
def test_an_estimate_offers_what_the_call_would_try(
    starts: Starts, limit: float, options: dict[str, Any], effort: Any, offered: list[str]
) -> None:
    starts.keyed(*THREE, *options.values())
    request = ResearchRequest(query="q", effort=effort)
    estimate = WebRouter().estimate(request, budget=Budget(time_limit_s=limit), **options)
    assert [candidate.id for candidate in estimate.candidates] == _ids(offered)


def test_an_estimate_for_linkup_named_is_priced_at_low(starts: Starts) -> None:
    starts.keyed("linkup")
    estimate = WebRouter().estimate(ResearchRequest(query="q"), provider="linkup", budget=Budget(time_limit_s=300))
    assert estimate.expected_usd == 0.25, "Linkup's price at low, not the $1.50 of its default"


def numbers(text: str) -> set[float]:
    """Every number in ``text``."""
    return {float(number) for number in re.findall(r"\d+(?:\.\d+)?", text)}
