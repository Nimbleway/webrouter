"""``optimize_for`` on one call: it orders that call, with a router attached or none, and wins over the router's."""

from __future__ import annotations

import inspect
import socket
import warnings
from typing import Any

import pytest

from tests.routing_helpers import Table, Tool, order, wr
from tests.routing_plugin_helpers import NAME, Tiny, entry, installed_fixture  # noqa: F401
from web_router import AsyncWebRouter, Budget, OptimizeForRouter, WebRouter
from web_router.exceptions_typed import InvalidParameterError
from web_router.routing.cheapest import cheapest_first
from web_router.routing.contract import Candidate, RouteDecision, RouteRequest
from web_router.routing.plugin_router import PluginRouter
from web_router.routing.registry import resolve_router
from web_router.routing.remote import RemoteRouter
from web_router.routing.wire import request_from_wire, request_to_wire

URL = "https://router.example.com/route"
ROUTERS = [WebRouter, AsyncWebRouter]
GOALS = [("cost", "cheap"), ("speed", "fast"), ("quality", "accurate"), ("balanced", None)]


class _Asked:
    """A router that keeps what it was shown and decides nothing."""

    def __init__(self) -> None:
        self.requests: list[RouteRequest] = []

    def route(self, req: RouteRequest) -> RouteDecision:
        self.requests.append(req)
        return RouteDecision(tools=["search"])


async def _call(router: Any, name: str, **options: Any) -> Any:
    result = getattr(router, name)("https://a.test" if name == "extract" else "q", **options)
    return await result if inspect.isawaitable(result) else result


@pytest.mark.parametrize("router_cls", ROUTERS)
@pytest.mark.parametrize(("goal", "first"), [("speed", "second"), ("cost", "first")])
async def test_with_no_router_a_goal_orders_the_call(
    router_cls: type, goal: str, first: str, tool: Tool, called: list[str], priced: Table
) -> None:
    priced.update(first=(0.001, 3.0), second=(0.003, 1.0), third=(0.002, 2.0))
    response = await _call(wr(router_cls), tool.name, optimize_for=goal)
    assert order(called)[0] == first
    assert (response.decision.router, response.decision.optimize_for) == ("optimize_for", goal)


@pytest.mark.parametrize("router_cls", ROUTERS)
async def test_a_goal_on_the_call_wins_over_the_routers(
    router_cls: type, tool: Tool, called: list[str], priced: Table
) -> None:
    priced.update(first=(0.001, 3.0), second=(0.003, 1.0), third=(0.002, 2.0))
    router = wr(router_cls, router=OptimizeForRouter(optimize_for="cost"))
    await _call(router, tool.name, optimize_for="speed")
    assert order(called)[0] == "second"


async def test_balanced_on_the_call_turns_the_routers_goal_off(tool: Tool, called: list[str], priced: Table) -> None:
    priced.update(first=(0.003, 3.0), second=(0.002, 1.0), third=(0.001, 2.0))
    response = await _call(
        wr(WebRouter, router=OptimizeForRouter(optimize_for="cost")), tool.name, optimize_for="balanced"
    )
    assert order(called)[0] == "first"
    assert (response.decision.prefer, response.decision.optimize_for) == (None, "balanced")


async def test_balanced_with_no_router_is_a_plain_call(tool: Tool, called: list[str]) -> None:
    response = await _call(wr(WebRouter), tool.name, optimize_for="balanced")
    assert (response.decision.router, response.decision.optimize_for) == (None, "balanced")


async def test_a_budget_still_caps_a_call_with_a_goal(tool: Tool, called: list[str], priced: Table) -> None:
    priced.update(first=(0.001, 3.0), second=(0.5, 1.0), third=(0.002, 2.0))
    await _call(wr(WebRouter), tool.name, optimize_for="speed", budget=Budget(max_cost_usd=0.01))
    assert "second" not in called
    assert order(called)[0] == "third"


@pytest.mark.parametrize("router_cls", ROUTERS)
@pytest.mark.parametrize("name", ["search", "extract", "answer", "research", "browse", "plan"])
async def test_an_unknown_goal_names_the_four(router_cls: type, name: str) -> None:
    with pytest.raises(InvalidParameterError, match="'balanced', 'cost', 'speed', 'quality'"):
        await _call(router_cls(), name, optimize_for="cheap")


def test_a_jobs_start_takes_no_goal() -> None:
    with WebRouter() as router, pytest.raises(TypeError, match="optimize_for"):
        router.submit_research("q", optimize_for="cost")  # type: ignore[call-arg]


@pytest.mark.parametrize(("goal", "prefer"), GOALS)
def test_an_attached_router_is_shown_the_goal_under_both_names(goal: Any, prefer: str | None) -> None:
    asked = _Asked()
    WebRouter(router=asked).plan("q", optimize_for=goal)
    WebRouter(router=asked).plan("q")
    assert [(req.optimize_for, req.prefer) for req in asked.requests] == [(goal, prefer), (None, None)]


def test_a_plan_with_no_router_is_ordered_by_its_goal(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("EXA_API_KEY", "TAVILY_API_KEY", "PARALLEL_API_KEY"):
        monkeypatch.setenv(name, "test-key")
    by_router = WebRouter(router=OptimizeForRouter(optimize_for="speed")).plan("q", tool="search")
    by_call = WebRouter().plan("q", tool="search", optimize_for="speed")
    assert by_call.providers == by_router.providers != WebRouter().plan("q", tool="search").providers


@pytest.mark.parametrize(("goal", "prefer"), GOALS)
def test_the_goal_travels_beside_the_older_name(goal: Any, prefer: str | None) -> None:
    candidate = Candidate(tool="search", provider="exa")
    sent = request_to_wire(RouteRequest(prompt="q", candidates=(candidate,), deadline_s=1.0, optimize_for=goal))
    assert (sent["optimize_for"], sent.get("prefer")) == (goal, prefer)
    assert request_from_wire(sent).optimize_for == goal


def test_a_request_with_no_goal_is_the_payload_it_was() -> None:
    sent = request_to_wire(RouteRequest(prompt="q", candidates=(), deadline_s=1.0))
    assert not {"optimize_for", "prefer"} & set(sent)


@pytest.mark.parametrize(
    "build",
    [
        lambda: RemoteRouter(url=URL, prefer="cheap"),
        lambda: WebRouter(router="remote", router_config={"url": URL, "prefer": "cheap"}),
        lambda: resolve_router("data-driven", {"prefer": "cheap"}),
        lambda: resolve_router("data-driven", {"prefer": "cheap", "optimize_for": "speed"}),
    ],
    ids=["class", "name", "takes only prefer", "given both"],
)
def test_prefer_warns_once_at_the_callers_line(build: Any) -> None:
    with pytest.warns(DeprecationWarning, match="optimize_for='cost'") as caught:
        build()
    assert [warning.filename for warning in caught] == [__file__]


def test_optimize_for_warns_of_nothing() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        OptimizeForRouter(optimize_for="cost")
        resolve_router("data-driven", {"optimize_for": "cost"})
        WebRouter().plan("q", optimize_for="cost")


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


@pytest.mark.parametrize("router_cls", ROUTERS)
@pytest.mark.parametrize("made", [True, False], ids=["a plan", "a prompt"])
async def test_run_refuses_an_unknown_goal(router_cls: type, made: bool) -> None:
    plan = WebRouter().plan("q") if made else "q"
    with pytest.raises(InvalidParameterError, match="'balanced', 'cost', 'speed', 'quality'"):
        result = router_cls().run(plan, optimize_for="cheap")
        if inspect.isawaitable(result):
            await result


@pytest.mark.parametrize("router_cls", ROUTERS)
@pytest.mark.parametrize("name", ["plan", "run"])
async def test_an_unknown_goal_is_refused_before_a_url_is_looked_up(
    monkeypatch: pytest.MonkeyPatch, router_cls: type, name: str
) -> None:
    looked_up: list[Any] = []
    monkeypatch.setattr(socket, "getaddrinfo", lambda *args, **kwargs: looked_up.append(args) or [])
    with pytest.raises(InvalidParameterError, match="'balanced', 'cost', 'speed', 'quality'"):
        result = getattr(router_cls(url_policy="public_only"), name)("https://example.com", optimize_for="cheap")
        if inspect.isawaitable(result):
            await result
    assert looked_up == []


def test_a_plan_ordered_by_a_goal_is_offered_no_vendor_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("EXA_API_KEY", "TAVILY_API_KEY"):
        monkeypatch.setenv(name, "test-key")
    router = WebRouter(route_modes=True)
    plan = router.plan("q", tool="search", optimize_for="speed")
    assert plan.decision is not None and plan.decision.offered is not None
    assert all(candidate.count(":") == 1 for candidate in plan.decision.offered)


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
