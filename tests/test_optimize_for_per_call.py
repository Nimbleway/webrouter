"""``optimize_for`` on one call: it orders that call, with a router attached or none, and wins over the router's."""

from __future__ import annotations

import inspect
import warnings
from typing import Any

import pytest

from tests.routing_helpers import Table, Tool, order, wr
from web_router import AsyncWebRouter, Budget, PreferredRouter, WebRouter
from web_router.exceptions_typed import InvalidParameterError
from web_router.routing.contract import Candidate, RouteDecision, RouteRequest
from web_router.routing.registry import resolve_router
from web_router.routing.wire import request_from_wire, request_to_wire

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
    assert (response.decision.router, response.decision.optimize_for) == ("preferred", goal)


@pytest.mark.parametrize("router_cls", ROUTERS)
async def test_a_goal_on_the_call_wins_over_the_routers(
    router_cls: type, tool: Tool, called: list[str], priced: Table
) -> None:
    priced.update(first=(0.001, 3.0), second=(0.003, 1.0), third=(0.002, 2.0))
    router = wr(router_cls, router=PreferredRouter(optimize_for="cost"))
    await _call(router, tool.name, optimize_for="speed")
    assert order(called)[0] == "second"


async def test_balanced_on_the_call_turns_the_routers_goal_off(tool: Tool, called: list[str], priced: Table) -> None:
    priced.update(first=(0.003, 3.0), second=(0.002, 1.0), third=(0.001, 2.0))
    response = await _call(
        wr(WebRouter, router=PreferredRouter(optimize_for="cost")), tool.name, optimize_for="balanced"
    )
    assert order(called)[0] == "first"
    assert response.decision.prefer is None


async def test_balanced_with_no_router_is_a_plain_call(tool: Tool, called: list[str]) -> None:
    response = await _call(wr(WebRouter), tool.name, optimize_for="balanced")
    assert response.decision is None or response.decision.router is None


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
    by_router = WebRouter(router=PreferredRouter(optimize_for="speed")).plan("q", tool="search")
    by_call = WebRouter().plan("q", tool="search", optimize_for="speed")
    assert by_call.providers == by_router.providers != WebRouter().plan("q", tool="search").providers


@pytest.mark.parametrize(("goal", "prefer"), GOALS)
def test_the_goal_travels_beside_the_older_name(goal: Any, prefer: str | None) -> None:
    candidate = Candidate(tool="search", provider="exa")
    sent = request_to_wire(RouteRequest(prompt="q", candidates=(candidate,), deadline_s=1.0, optimize_for=goal))
    assert (sent["optimize_for"], sent.get("prefer")) == (goal, prefer)
    assert request_from_wire(sent).optimize_for == goal
    assert request_from_wire({**sent, "optimize_for": "a-later-goal"}).optimize_for is None


def test_a_request_with_no_goal_is_the_payload_it_was() -> None:
    sent = request_to_wire(RouteRequest(prompt="q", candidates=(), deadline_s=1.0))
    assert not {"optimize_for", "prefer"} & set(sent)


@pytest.mark.parametrize(
    "build",
    [
        lambda: PreferredRouter("cheap"),
        lambda: WebRouter(router="preferred", router_config={"prefer": "cheap"}),
        lambda: resolve_router("data-driven", {"prefer": "cheap"}),
    ],
    ids=["class", "name", "takes only prefer"],
)
def test_prefer_warns_once_at_the_callers_line(build: Any) -> None:
    with pytest.warns(DeprecationWarning, match="optimize_for='cost'") as caught:
        build()
    assert [warning.filename for warning in caught] == [__file__]


def test_optimize_for_warns_of_nothing() -> None:
    with warnings.catch_warnings():
        warnings.simplefilter("error", DeprecationWarning)
        PreferredRouter(optimize_for="cost")
        resolve_router("data-driven", {"optimize_for": "cost"})
        WebRouter().plan("q", optimize_for="cost")
