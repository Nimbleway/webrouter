"""The built-in ``optimize_for`` router: each call's backends by its goal, cost, speed or quality."""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any

import pytest

from tests.routing_helpers import Table, Tool, order, wr
from web_router import AsyncWebRouter, Budget, OptimizeForRouter, PreferredRouter, WebRouter
from web_router.exceptions import ConfigurationError
from web_router.routing.accuracy import shipped_scores
from web_router.routing.contract import Candidate, RouteDecision, RouteRequest

SCORES = {"search": {"a": 0.2, "b": 0.5, "c:c-deep": 0.9}}


def _req(*candidates: Candidate) -> RouteRequest:
    return RouteRequest(prompt="q", candidates=candidates, deadline_s=1.0)


def _preferred(goal: Any, **kwargs: Any) -> PreferredRouter:
    with pytest.warns(DeprecationWarning):
        return PreferredRouter(optimize_for=goal, **kwargs)


def _c(provider: str, cost: float | None = None, p90: float | None = None, **kw: Any) -> Candidate:
    return Candidate(tool="search", provider=provider, est_cost_usd=cost, est_latency_s=p90, **kw)


@pytest.fixture(autouse=True)
def _known(monkeypatch: pytest.MonkeyPatch) -> None:
    """Score the fake backends a, b and c, and c's one mode, as the registry and price list would."""
    monkeypatch.setattr("web_router.registry.available_providers", lambda: ["a", "b", "c"])
    monkeypatch.setattr("web_router.prices_modes.canonical_parts", lambda provider, method, parts: "+".join(parts))


@pytest.mark.parametrize(
    ("prefer", "goal", "expected"),
    [
        ("cheap", "cost", ["b", "a", "c", "u"]),
        ("fast", "speed", ["c", "a", "b", "u"]),
        ("accurate", "quality", ["b", "a", "u", "c"]),
    ],
)
def test_it_orders_by_its_goal_unknowns_last(prefer: str, goal: Any, expected: list[str]) -> None:
    offered = (_c("u"), _c("a", 0.01, 2.0), _c("b", 0.0, 3.0), _c("c", 0.02, 1.0))
    decision = OptimizeForRouter(goal, accuracy=SCORES if goal == "quality" else None).route(_req(*offered))
    assert (decision.providers, decision.tools) == ({"search": expected}, None), "it never changes the method"
    assert (decision.prefer, decision.optimize_for, decision.reason) == (prefer, goal, f"{goal} first")


def test_ties_keep_the_order_offered() -> None:
    offered = (_c("b", 0.01), _c("a", 0.01), _c("c", 0.01))
    assert OptimizeForRouter("cost").route(_req(*offered)).providers == {"search": ["b", "a", "c"]}


def test_each_method_is_ordered_on_its_own() -> None:
    offered = (_c("a", 0.5), Candidate(tool="extract", provider="b", est_cost_usd=0.1), _c("c", 0.0))
    assert OptimizeForRouter("cost").route(_req(*offered)).providers == {"search": ["c", "a"], "extract": ["b"]}


def test_a_mode_is_scored_on_its_own_and_a_member_that_is_not_the_measured_backend_is_unknown() -> None:
    offered = (_c("a"), _c("b", measured=False), _c("c", mode="c-deep"))
    router = OptimizeForRouter("quality", accuracy=SCORES)
    assert router.route_modes is True, "scores for a mode show the router modes"
    assert router.route(_req(*offered)).attempts == ["search:c:c-deep", "search:a", "search:b"]


def test_it_takes_no_older_value() -> None:
    with pytest.raises(ConfigurationError, match="'cost', 'speed', 'quality'; got 'cheap'"):
        OptimizeForRouter("cheap")  # type: ignore[arg-type]


def test_quality_with_no_scores_ranks_by_the_shipped_ones() -> None:
    router = OptimizeForRouter("quality")
    assert (router.scores, router.route_modes) == (shipped_scores(), False)
    shipped = router.scores["search"]
    low, high = sorted(shipped, key=shipped.__getitem__)[:: len(shipped) - 1]
    offered = (_c("u"), _c(low), _c(high), _c(high, measured=False))
    assert router.route(_req(*offered)).providers == {"search": [high, low, "u", high]}


@pytest.mark.parametrize("goal", ["balanced", "cost", "speed", "quality"])
def test_scores_that_hold_none_are_refused_at_any_goal(goal: Any) -> None:
    with pytest.raises(ConfigurationError, match="holds no scores"):
        OptimizeForRouter(goal, accuracy={})


@pytest.mark.parametrize("build", [OptimizeForRouter, _preferred], ids=["optimize_for", "preferred"])
def test_a_cost_router_keeps_scores_for_a_call_that_asks_for_quality(build: Any) -> None:
    router = build("cost", accuracy=SCORES)
    offered = _req(_c("a", 0.01), _c("b", 0.02))
    assert router.route(offered).providers == {"search": ["a", "b"]}, "by cost, scores or not"
    assert router.route(replace(offered, optimize_for="quality")).providers == {"search": ["b", "a"]}


@pytest.mark.parametrize("goal", ["balanced", "cost", "speed"])
def test_scores_for_a_mode_show_modes_only_to_a_quality_router(goal: Any) -> None:
    assert OptimizeForRouter(goal, accuracy=SCORES).route_modes is False
    assert OptimizeForRouter(goal, accuracy=SCORES, route_modes=True).route_modes is True


def test_it_reads_scores_from_a_file_and_shows_modes_only_when_one_is_scored(tmp_path: Any) -> None:
    path = tmp_path / "scores.json"
    path.write_text('{"search": {"a": 0.4}}', encoding="utf-8")
    router = OptimizeForRouter("quality", accuracy=str(path))
    assert (router.scores, router.route_modes) == ({"search": {"a": 0.4}}, False)


@pytest.mark.parametrize("router_cls", [WebRouter, AsyncWebRouter])
async def test_built_by_name_it_runs_the_fastest_member_first(
    router_cls: type, tool: Tool, called: list[str], priced: Table, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Longer than the 50 ms default: a pause on a CI runner can outlast that, and the router is then dropped.
    monkeypatch.setattr("web_router.routing._forms.ROUTER_TIMEOUT_S", 5.0)
    priced.update(first=(0.001, 3.0), second=(0.003, 1.0), third=(0.002, 2.0))
    router = wr(router_cls, router="optimize_for", router_config={"optimize_for": "speed"})
    arg = "https://a.test" if tool.name == "extract" else "q"
    result = getattr(router, tool.name)(arg, budget=Budget(max_cost_usd=1.0))
    response = await result if router_cls is AsyncWebRouter else result
    assert order(called)[0] == "second"
    assert response.decision.merged == [f"{tool.name}:{name}" for name in ("second", "third", "first")]
    assert (response.decision.router, response.decision.prefer) == ("optimize_for", "fast")


def test_a_busy_machine_does_not_cost_the_call_its_goal(monkeypatch: pytest.MonkeyPatch) -> None:
    """The default router limit, 50 ms, can pass before a loaded machine starts the sort."""
    route = OptimizeForRouter.route

    def late(self: OptimizeForRouter, req: RouteRequest) -> RouteDecision:
        time.sleep(0.15)
        return route(self, req)

    monkeypatch.setattr(OptimizeForRouter, "route", late)
    decision = WebRouter(router=OptimizeForRouter("cost")).plan("q").decision
    assert decision is not None
    assert decision.reason == "cost first"


@pytest.mark.parametrize("build", [OptimizeForRouter, _preferred], ids=["optimize_for", "preferred"])
@pytest.mark.parametrize(("goal", "expected"), [("cost", ["a", "c"]), ("speed", ["c", "a"])])
def test_modes_shown_by_default_are_ranked_only_for_quality(build: Any, goal: Any, expected: list[str]) -> None:
    offered = _req(_c("a", 0.01, 2.0), _c("c", 0.02, 1.0), _c("c", 0.0, 0.5, mode="c-deep"))
    default, asked = build("quality", accuracy=SCORES), build("quality", accuracy=SCORES, route_modes=True)
    decision = default.route(replace(offered, optimize_for=goal))
    assert (decision.providers, decision.attempts) == ({"search": expected}, None)
    assert asked.route(replace(offered, optimize_for=goal)).attempts[0] == "search:c:c-deep"
    assert default.route(offered).attempts[0] == "search:c:c-deep"
