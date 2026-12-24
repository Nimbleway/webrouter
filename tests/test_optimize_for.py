"""``optimize_for``: the shared name of a router's goal, beside the older ``prefer``."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from functools import partial
from typing import Any

import pytest

from web_router import Budget, OptimizeForRouter, PreferredRouter, WebRouter
from web_router.exceptions import ConfigurationError
from web_router.routing import registry
from web_router.routing.contract import Candidate, RouteRequest
from web_router.routing.decider_router import DeciderRouter
from web_router.routing.registry import resolve_router
from web_router.routing.remote import RemoteRouter
from web_router.types_decision import GOAL_OF, DecisionRecord, goal_for_prefer

GOALS = [("cost", "cheap"), ("speed", "fast"), ("quality", "accurate"), ("balanced", None)]
URL = "https://router.example/route"


class _Decider:
    def decide(self, question: Any) -> Any:
        raise AssertionError("not asked")


@pytest.mark.parametrize(("goal", "prefer"), GOALS)
def test_every_router_takes_the_goal_as_its_preference(goal: Any, prefer: str | None) -> None:
    routers = (
        OptimizeForRouter(optimize_for=goal),
        DeciderRouter(_Decider(), optimize_for=goal),
        RemoteRouter(url=URL, optimize_for=goal),
        resolve_router("optimize_for", {"optimize_for": goal})[0],
    )
    assert [getattr(router, "prefer", "unset") for router in routers] == [prefer] * 4


def test_the_goal_wins_over_the_older_name() -> None:
    assert DeciderRouter(_Decider(), prefer="cheap", optimize_for="speed").prefer == "fast"


@pytest.mark.parametrize("goal", ["cheap", "", 1])
def test_an_unknown_goal_names_the_four(goal: Any) -> None:
    with pytest.raises(ConfigurationError, match="'balanced', 'cost', 'speed', 'quality'"):
        OptimizeForRouter(optimize_for=goal)


def test_balanced_names_the_method_and_ranks_nothing() -> None:
    dear, free = (Candidate(tool="search", provider=name, est_cost_usd=cost) for name, cost in (("a", 0.5), ("b", 0.0)))
    decision = OptimizeForRouter(optimize_for="balanced").route(
        RouteRequest(prompt="q", candidates=(dear, free), deadline_s=1.0)
    )
    assert (decision.tools, decision.providers, decision.prefer) == (["search"], None, None)


@pytest.mark.parametrize("budget", [None, Budget(max_cost_usd=0.05)])
def test_balanced_plans_the_order_of_a_router_with_no_goal(monkeypatch: pytest.MonkeyPatch, budget: Any) -> None:
    for name in ("EXA_API_KEY", "TAVILY_API_KEY", "PARALLEL_API_KEY"):
        monkeypatch.setenv(name, "test-key")
    plain = WebRouter().plan("q", tool="search", budget=budget)
    balanced = WebRouter(router="optimize_for", router_config={"optimize_for": "balanced"}).plan(
        "q", tool="search", budget=budget
    )
    assert balanced.providers == plain.providers


@pytest.mark.parametrize(("goal", "prefer"), GOALS)
def test_a_named_router_that_takes_only_prefer_gets_the_goal(goal: str, prefer: str | None) -> None:
    router, _ = resolve_router("data-driven", {"optimize_for": goal})
    older, _ = resolve_router("data-driven", {} if prefer is None else {"prefer": prefer})
    request = RouteRequest(
        prompt="weather in paris",
        candidates=tuple(
            Candidate(tool="search", provider=name, est_cost_usd=cost, est_latency_s=p90)
            for name, cost, p90 in (("exa", 0.007, 1.0), ("tavily", 0.008, 0.9), ("parallel", 0.001, 3.0))
        ),
        deadline_s=5.0,
        pinned_tool="search",
    )
    assert router is not None and older is not None
    expected = older.route(request)  # type: ignore[union-attr]
    if goal == "balanced":  # the same order, and the record can name it
        expected = replace(expected, optimize_for="balanced")
    assert router.route(request) == expected


def test_a_factory_with_open_ended_config_gets_the_goal_under_its_own_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    built: list[dict[str, Any]] = []

    def factory(*, prefer: Any = None, **config: Any) -> OptimizeForRouter:
        built.append({"prefer": prefer, **config})
        return OptimizeForRouter("cost")

    monkeypatch.setitem(registry._CUSTOM_ROUTERS, "open-ended", factory)
    resolve_router("open-ended", {"optimize_for": "speed"})
    assert built == [{"prefer": None, "optimize_for": "speed"}]


def _requires_prefer(*, prefer: Any) -> OptimizeForRouter:
    return OptimizeForRouter(GOAL_OF[prefer] if prefer else "balanced")


def test_a_factory_that_needs_prefer_takes_no_balanced_goal(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(registry._CUSTOM_ROUTERS, "needs-prefer", _requires_prefer)
    with pytest.raises(ConfigurationError, match=r"takes no `balanced` goal.*'cost', 'speed' or 'quality'"):
        resolve_router("needs-prefer", {"optimize_for": "balanced"})


def test_a_factory_with_a_default_prefer_is_given_none_for_balanced(monkeypatch: pytest.MonkeyPatch) -> None:
    built: list[Any] = []

    def factory(*, prefer: Any = "cheap") -> OptimizeForRouter:
        built.append(prefer)
        return OptimizeForRouter("balanced")

    monkeypatch.setitem(registry._CUSTOM_ROUTERS, "default-prefer", factory)
    resolve_router("default-prefer", {"optimize_for": "balanced"})
    assert built == [None]


@pytest.mark.parametrize(("goal", "prefer"), GOALS)
def test_the_record_names_the_goal(goal: str, prefer: Any) -> None:
    assert DecisionRecord(prefer=prefer).optimize_for == (None if prefer is None else goal)


@pytest.mark.parametrize("name", ["preferred", "data-driven"])
def test_an_unset_goal_leaves_the_older_name_in_force(name: str) -> None:
    router, _ = resolve_router(name, {"prefer": "cheap", "optimize_for": None})
    assert getattr(router, "prefer", "unset") == "cheap"


@pytest.mark.parametrize(
    "router", [PreferredRouter, partial(DeciderRouter, _Decider()), partial(RemoteRouter, url=URL)]
)
def test_a_misspelled_prefer_is_refused_beside_a_goal(router: Callable[..., object]) -> None:
    with pytest.raises(ConfigurationError, match="cheep"):
        router(prefer="cheep", optimize_for="cost")


def test_a_misspelled_prefer_is_refused_beside_an_installed_routers_goal() -> None:
    with pytest.raises(ConfigurationError, match="cheep"):
        resolve_router("data-driven", {"prefer": "cheep", "optimize_for": "cost"})


@pytest.mark.parametrize("prefer", [None, "balanced", "cost", [], {}])
def test_only_an_older_value_names_a_goal(prefer: object) -> None:
    assert goal_for_prefer(prefer) is None
