"""Governance events of ``plan()`` and of the runs of a plan: whose call each is, and what a plan may put in one."""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import asdict

import pytest

from tests.attempts_helpers import CHAIN, fake_backends
from tests.governance.events_helpers import told
from web_router import AsyncWebRouter, Budget, GovernanceViolation, InvalidParameterError, ProviderError, WebRouter
from web_router.governance import GovernanceEvent, governance_events
from web_router.registry import get_browse_provider_class
from web_router.routing import Deny, Plan, attempt_hooks
from web_router.types_browse import BrowseProgress
from web_router.types_decision import DecisionRecord


def _hand_plan(*order: str, decision_id: str | None = "plan-7") -> Plan:
    plan = WebRouter(provider_config=CHAIN).plan("q", tool="search")
    decision = plan.decision.model_copy(update={"decision_id": decision_id})
    return Plan(prompt="q", tool="search", params={"query": "q"}, providers={"search": order}, decision=decision)


def test_a_reused_plan_gets_a_fresh_call_id(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    plan, events = _hand_plan("exa"), list[GovernanceEvent]()
    with governance_events(events.append):
        WebRouter(provider_config=CHAIN).run(plan)
        WebRouter(provider_config=CHAIN).run(plan)
        asyncio.run(AsyncWebRouter(provider_config=CHAIN).run(plan))
    assert told(events) == [("admitted", "exa"), ("completed", None)] * 3
    assert len({event.call_id for event in events}) == 3 and "plan-7" not in {event.call_id for event in events}
    assert {event.decision_id for event in events} == {"plan-7"}


@pytest.mark.parametrize(
    "text", ["what a user asked", "https://example.com/private", "example.com/p", "me:pw@host", "x" * 129]
)
def test_a_plan_made_by_hand_smuggles_no_text(monkeypatch: pytest.MonkeyPatch, text: str) -> None:
    fake_backends(monkeypatch)
    plan, events = _hand_plan(f"exa:{text}", decision_id=text), list[GovernanceEvent]()
    with governance_events(events.append), contextlib.suppress(ProviderError, InvalidParameterError):
        WebRouter(provider_config=CHAIN).run(plan)
    assert events and text not in str([asdict(event) for event in events])


def test_planning_is_a_call_of_its_own_that_shares_the_decision(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    for run in (WebRouter(provider_config=CHAIN).run, AsyncWebRouter(provider_config=CHAIN).run):
        events: list[GovernanceEvent] = []
        with governance_events(events.append):
            answered = run("q", tool="search")
            if asyncio.iscoroutine(answered):
                asyncio.run(answered)
        planned, *ran = events
        assert (planned.outcome, planned.attempts, planned.tool) == ("completed", 0, "search")
        assert planned.decision_id and {event.decision_id for event in ran} == {planned.decision_id}
        assert planned.call_id not in {event.call_id for event in ran}


def test_a_refusal_while_planning_istold(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    events: list[GovernanceEvent] = []
    admit = attempt_hooks(admit=lambda attempt: Deny("no"))
    with governance_events(events.append), admit, pytest.raises(GovernanceViolation):
        WebRouter(provider_config=CHAIN).run("q", tool="search")
    assert [event.outcome for event in events] == ["refused", "refused"] and events[-1].attempts == 0


def test_a_candidate_the_planning_budget_drops_is_told(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    events: list[GovernanceEvent] = []
    router = WebRouter(provider_config=CHAIN, router=lambda request: None)
    with governance_events(events.append):
        router.plan("q", tool="search", budget=Budget(max_cost_usd=0.0))
    assert {("over_budget", "exa"), ("over_budget", "tavily")} <= set(told(events))


def test_a_hand_made_plan_with_no_id_is_told_under_its_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    plan, events = _hand_plan("exa", decision_id=None), list[GovernanceEvent]()
    with governance_events(events.append):
        answered = WebRouter(provider_config=CHAIN).run(plan)
    assert answered.decision and answered.decision.decision_id
    assert {event.decision_id for event in events} == {answered.decision.decision_id}


async def test_a_planned_jobs_start_is_told_under_the_id_on_its_record(monkeypatch: pytest.MonkeyPatch) -> None:
    async def running(self: object, *asked: object) -> BrowseProgress:
        return BrowseProgress(job_id="j", state="running")

    monkeypatch.setenv("BROWSER_USE_API_KEY", "test-key")
    monkeypatch.setattr(get_browse_provider_class("browser-use"), "_abegin", running)
    monkeypatch.setattr(get_browse_provider_class("browser-use"), "_afetch", running)
    by_hand = {"params": {"task": "t"}, "providers": {"browse": ("browser-use",)}, "decision": DecisionRecord()}
    events: list[GovernanceEvent] = []
    with governance_events(events.append):
        job, _, _ = await AsyncWebRouter().submit_planned(Plan(prompt="t", tool="browse", **by_hand), None, 0.0)
    assert told(events) == [("admitted", "browser-use"), ("completed", None)]
    assert job.decision and {event.decision_id for event in events} == {job.decision.decision_id}
