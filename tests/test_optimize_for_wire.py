"""The goal end to end: on the wire both ways, in every serialized decision, and past callers that predate it."""

from __future__ import annotations

import asyncio
import json
from importlib import resources
from typing import Any

import pytest

from tests.decider_helpers import respond, serve
from tests.routing_helpers import wr
from web_router import AsyncWebRouter, Candidate, OptimizeForRouter, RouteDecision, RouteRequest, WebRouter
from web_router.cli import run
from web_router.mcp.tools import WebRouterTools
from web_router.routing.goal_names import goal_of
from web_router.routing.remote import RemoteRouter
from web_router.routing.wire import WireError, decision_from_wire, decision_to_wire, request_from_wire, request_to_wire
from web_router.types_decision import DecisionRecord

URL = "http://localhost:9000/route"
REQ = RouteRequest(prompt="q", candidates=(Candidate(tool="search", provider="exa"),), deadline_s=1)
GOALS = [("cost", "cheap"), ("speed", "fast"), ("quality", "accurate"), ("balanced", None)]
CASES = json.loads(
    (resources.files("web_router") / "data/schemas/router/v1/conformance.json").read_text(encoding="utf-8")
)
READERS = [("requests", request_from_wire, request_to_wire), ("decisions", decision_from_wire, decision_to_wire)]


@pytest.mark.parametrize(
    ("read", "write", "case"),
    [
        pytest.param(read, write, case, id=f"{kind}: {case['name']}")
        for kind, read, write in READERS
        for case in CASES[kind]
    ],
)
def test_each_conformance_case_reads_as_it_says_and_is_sent_by_both_names(read: Any, write: Any, case: Any) -> None:
    if case.get("refused"):
        with pytest.raises(WireError, match="'balanced', 'cost', 'speed', 'quality'"):
            read(case["body"])
        return
    seen = read(case["body"])
    assert goal_of(seen) == case["goal"]
    sent = write(seen)
    assert (sent.get("optimize_for"), sent.get("prefer")) == (case["goal"], dict(GOALS).get(case["goal"]))
    assert goal_of(read(sent)) == case["goal"]


@pytest.mark.parametrize("echo", CASES["echoes"], ids=lambda echo: echo["name"])
async def test_a_service_is_sent_and_answers_each_goal(monkeypatch: pytest.MonkeyPatch, echo: Any) -> None:
    server = serve(monkeypatch, lambda _: respond(echo["decision"]))
    goal = echo["request"]["optimize_for"]
    decision = await RemoteRouter(url=URL, optimize_for=goal).aroute(REQ)
    sent = server.body()
    assert {name: sent.get(name) for name in ("optimize_for", "prefer")} == {
        name: echo["request"].get(name) for name in ("optimize_for", "prefer")
    }
    assert decision.optimize_for == goal


@pytest.mark.parametrize(("call", "router", "sent"), [("speed", "cost", "speed"), ("balanced", "cost", "balanced")])
async def test_the_calls_goal_is_sent_over_the_routers(
    monkeypatch: pytest.MonkeyPatch, call: Any, router: Any, sent: str
) -> None:
    server = serve(monkeypatch, lambda _: respond({"schema": 1, "providers": {"search": ["exa"]}}))
    asked = RouteRequest(prompt="q", candidates=REQ.candidates, deadline_s=1, optimize_for=call)
    decision = await RemoteRouter(url=URL, optimize_for=router).aroute(asked)
    assert (server.body()["optimize_for"], decision.optimize_for) == (sent, sent)


@pytest.mark.parametrize(("asked", "met"), [("speed", "speed"), ("balanced", "balanced"), (None, "cost")])
def test_a_service_ranks_by_the_goal_it_is_sent_before_its_own(asked: Any, met: str) -> None:
    sent = request_to_wire(RouteRequest(prompt="q", candidates=REQ.candidates, deadline_s=1, optimize_for=asked))
    answer = OptimizeForRouter(optimize_for="cost").route(request_from_wire(sent))
    assert decision_to_wire(answer)["optimize_for"] == met


def test_an_unknown_goal_names_the_four_when_a_decision_is_built() -> None:
    with pytest.raises(ValueError, match="'balanced', 'cost', 'speed', 'quality'"):
        RouteDecision(optimize_for="cheap")  # type: ignore[arg-type]


@pytest.fixture
def keyed(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("EXA_API_KEY", "TAVILY_API_KEY"):
        monkeypatch.setenv(name, "test-key")


@pytest.mark.usefixtures("keyed")
@pytest.mark.parametrize(("goal", "older"), GOALS)
@pytest.mark.parametrize("router", [None, OptimizeForRouter(optimize_for="cost")], ids=["no router", "router"])
def test_the_serialized_record_names_the_calls_goal(router: Any, goal: Any, older: str | None) -> None:
    record = WebRouter(router=router).plan("q", tool="search", optimize_for=goal).decision
    assert record is not None
    shown = json.loads(record.model_dump_json(exclude_none=True))
    assert (shown.get("optimize_for"), shown.get("prefer")) == (goal, older)


@pytest.mark.parametrize("tool", ["search"], indirect=True)
@pytest.mark.parametrize(("goal", "older"), [("cost", "cheap"), ("balanced", None)])
@pytest.mark.usefixtures("tool", "called")
def test_the_cli_prints_the_calls_goal(
    goal: str, older: str | None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("web_router.cli.WebRouter", lambda: wr(use_environment=False))
    assert run(["search", "q", "--optimize-for", goal]) == 0
    decision = json.loads(capsys.readouterr().out).get("decision") or {}
    assert (decision.get("optimize_for"), decision.get("prefer")) == (goal, older)


@pytest.mark.usefixtures("keyed")
@pytest.mark.parametrize(("goal", "older"), [("cost", "cheap"), ("quality", "accurate"), ("balanced", None)])
async def test_mcp_names_the_calls_goal(goal: str, older: str | None) -> None:
    shown = await WebRouterTools().call("web_run", {"prompt": "q", "dry_run": True, "optimize_for": goal})
    assert (shown["decision"].get("optimize_for"), shown["decision"].get("prefer")) == (goal, older)


def test_a_record_stored_before_the_field_still_names_its_goal() -> None:
    assert DecisionRecord.model_validate({"prefer": "fast"}).optimize_for == "speed"


class _Reached(Exception):
    """``plan`` was called with the arguments it takes."""


class _Older(WebRouter):
    def plan(self, prompt: str, *, budget: Any = None, tool: Any = None, allowed_tools: Any = None) -> Any:  # type: ignore[override]
        raise _Reached


class _AsyncOlder(AsyncWebRouter):
    async def plan(self, prompt: str, *, budget: Any = None, tool: Any = None, allowed_tools: Any = None) -> Any:  # type: ignore[override]
        raise _Reached


class _Keeps(AsyncWebRouter):
    goal: Any = None

    async def plan(self, prompt: str, **options: Any) -> Any:
        self.goal = options["optimize_for"]
        raise _Reached


def test_run_leaves_an_unset_goal_out_of_a_plan_that_predates_it() -> None:
    with pytest.raises(_Reached):
        _Older().run("q")
    with pytest.raises(_Reached):
        asyncio.run(_AsyncOlder().run("q"))


async def test_mcp_leaves_an_unset_goal_out_of_a_plan_that_predates_it() -> None:
    with pytest.raises(_Reached):
        await WebRouterTools(_AsyncOlder()).call("web_run", {"prompt": "q", "dry_run": True})


async def test_an_explicit_balanced_still_reaches_plan() -> None:
    router = _Keeps()
    with pytest.raises(_Reached):
        await router.run("q", optimize_for="balanced")
    by_run, router.goal = router.goal, None
    with pytest.raises(_Reached):
        await WebRouterTools(router).call("web_run", {"prompt": "q", "dry_run": True, "optimize_for": "balanced"})
    assert (by_run, router.goal) == ("balanced", "balanced")
