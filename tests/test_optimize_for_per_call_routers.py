"""A call's ``optimize_for`` beside an attached router: one that decides nothing, and router plugins. Offline."""

from __future__ import annotations

from typing import Any

import pytest

from tests.routing_helpers import Table, Tool, order, wr
from tests.routing_plugin_helpers import NAME, Tiny, entry, installed_fixture  # noqa: F401
from tests.test_optimize_for_per_call import _Asked, _call
from web_router import WebRouter
from web_router.routing.cheapest import cheapest_first
from web_router.routing.contract import RouteDecision, RouteRequest
from web_router.routing.plugin_router import PluginRouter
from web_router.routing.registry import resolve_router


class _Failing:
    def route(self, req: RouteRequest) -> RouteDecision:
        raise RuntimeError("down")


class _Ranks:
    """A router that ranks one backend of whatever method it is asked about."""

    def __init__(self, named: str, *, excluded: bool = False) -> None:
        self.named, self.excluded = named, excluded

    def route(self, req: RouteRequest) -> RouteDecision:
        tool = req.pinned_tool or "search"
        exclude = {f"{tool}:{self.named}": "no"} if self.excluded else {}
        return RouteDecision(providers={tool: [self.named]}, exclude=exclude)


@pytest.mark.parametrize(
    "router",
    [_Failing(), _Asked(), _Ranks("not-offered"), _Ranks("first", excluded=True)],
    ids=["fails", "ranks nothing", "ranks one not offered", "excludes what it ranks"],
)
async def test_a_router_that_ranks_nothing_leaves_the_calls_goal_in_force(
    router: Any, tool: Tool, called: list[str], priced: Table
) -> None:
    priced.update(first=(0.001, 3.0), second=(0.003, 1.0), third=(0.002, 2.0))
    response = await _call(wr(WebRouter, router=router), tool.name, optimize_for="speed")
    assert order(called)[0] == "second"
    assert response.decision.optimize_for == "speed"


@pytest.mark.parametrize("goal", ["speed", "balanced"])
def test_the_calls_goal_wins_over_the_one_data_driven_was_built_with(monkeypatch: Any, goal: Any) -> None:
    for name in ("EXA_API_KEY", "TAVILY_API_KEY", "PARALLEL_API_KEY", "PERPLEXITY_API_KEY"):
        monkeypatch.setenv(name, "test-key")

    def ranked(config: dict[str, Any], **options: Any) -> Any:
        router = WebRouter(router="data-driven", router_config=config)
        plan = router.plan("weather in paris", tool="search", **options)
        return plan.providers, plan.decision and plan.decision.optimize_for

    by_cost = ranked({"optimize_for": "cost"})
    assert by_cost[1] == "cost"
    assert ranked({"optimize_for": "cost"}, optimize_for=goal) == ranked({}, optimize_for=goal) != by_cost


def test_a_plugin_that_takes_both_names_is_warned_of_the_older_one(installed: list[Any]) -> None:
    installed.append(entry(NAME, f"{__name__}:_both"))
    with pytest.warns(DeprecationWarning, match="optimize_for='cost'") as caught:
        resolve_router(NAME, {"prefer": "cheap"})
    assert [warning.filename for warning in caught] == [__file__]


def _both(*, prefer: str | None = None, optimize_for: str | None = None) -> Tiny:
    return Tiny()


@pytest.mark.filterwarnings("ignore::DeprecationWarning")
async def test_cheapest_first_follows_the_calls_goal(tool: Tool, called: list[str], priced: Table) -> None:
    priced.update(first=(0.001, 3.0), second=(0.003, 1.0), third=(0.002, 2.0))
    await _call(wr(WebRouter, router=cheapest_first, route_tools=[tool.name]), tool.name, optimize_for="speed")
    assert order(called)[0] == "second"


async def test_a_routers_own_ranking_is_kept_over_the_calls_goal(tool: Tool, called: list[str], priced: Table) -> None:
    priced.update(first=(0.001, 3.0), second=(0.003, 1.0), third=(0.002, 2.0))
    response = await _call(wr(WebRouter, router=_Ranks("third")), tool.name, optimize_for="speed")
    assert order(called)[0] == "third"
    assert response.decision.optimize_for is None


def _data_driven_taking_both(*, prefer: str | None = None, optimize_for: str | None = None) -> Tiny:
    built = Tiny()
    built.extras = {name: goal for name, goal in (("prefer", prefer), ("optimize_for", optimize_for)) if goal}
    return built


@pytest.mark.parametrize("factory", ["_data_driven_taking_both", "tests.routing_plugin_helpers:Tiny"])
def test_data_driven_sends_one_goal_whatever_names_its_factory_takes(installed: list[Any], factory: str) -> None:
    value = factory if ":" in factory else f"{__name__}:{factory}"
    installed.append(entry("data-driven", value))
    with pytest.warns(DeprecationWarning, match="optimize_for='cost'") as caught:
        router, _ = resolve_router("data-driven", {"prefer": "cheap", "optimize_for": "speed"})
    assert [warning.filename for warning in caught] == [__file__]
    assert isinstance(router, PluginRouter)
    router.route(RouteRequest(prompt="q", candidates=(), deadline_s=1.0))
    plugin: Any = router.plugin
    assert plugin.extras == {}, "the factory is given neither name"
    assert (plugin.seen[-1]["optimize_for"], plugin.seen[-1]["prefer"]) == ("speed", "fast")


def test_data_driven_built_at_balanced_sends_it_and_keeps_the_order(monkeypatch: Any) -> None:
    for name in ("EXA_API_KEY", "TAVILY_API_KEY", "PARALLEL_API_KEY", "PERPLEXITY_API_KEY"):
        monkeypatch.setenv(name, "test-key")
    balanced = {"optimize_for": "balanced"}
    built, _ = resolve_router("data-driven", balanced)
    assert isinstance(built, PluginRouter)
    assert (built.optimize_for, built.prefer) == ("balanced", None)

    def plan(config: dict[str, Any]) -> Any:
        return WebRouter(router="data-driven", router_config=config).plan("weather in paris", tool="search")

    held, unset = plan(balanced), plan({})
    assert held.providers == unset.providers
    assert held.decision is not None and held.decision.optimize_for == "balanced"
