"""Governance events: one for every outcome, refusals before any backend included, and never a payload.

Offline: the fake Exa and Tavily of :mod:`tests.attempts_helpers` answer.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable
from dataclasses import asdict, fields
from typing import Any

import pytest

from tests.attempts_helpers import CHAIN, TAVILY, fake_backends, routed
from tests.governance.events_helpers import told
from web_router import (
    AllProvidersFailedError,
    AsyncWebRouter,
    Budget,
    BudgetExceededError,
    GovernanceUnavailable,
    GovernanceViolation,
    InvalidParameterError,
    ProviderError,
    WebRouter,
)
from web_router.governance import GovernanceEvent, governance_events
from web_router.routing import Attempt, Deny, Plan, attempt_hooks


def _hand_plan(*order: str, decision_id: str | None = "plan-7") -> Plan:
    plan = WebRouter(provider_config=CHAIN).plan("q", tool="search")
    decision = plan.decision.model_copy(update={"decision_id": decision_id})
    return Plan(prompt="q", tool="search", params={"query": "q"}, providers={"search": order}, decision=decision)


def test_the_schema_is_an_allowlist() -> None:
    """A new field is a decision about what an audit may hold: names, ids, codes and counts, never a payload."""
    assert {one.name for one in fields(GovernanceEvent)} == {
        "call_id",
        "tool",
        "outcome",
        "attempt_id",
        "provider",
        "mode",
        "error",
        "attempts",
        "decision_id",
    }


def _raises(attempt: Attempt) -> bool:
    raise RuntimeError("secret store down")


def _on_exa(answer: object) -> Callable[[Attempt], Any]:
    return lambda attempt: answer if attempt.provider == "exa" else True


STOPS: dict[str, tuple[Callable[[Attempt], Any], type[Exception], str]] = {
    "deny": (_on_exa(Deny("secret reason")), GovernanceViolation, "refused"),
    "raises": (_raises, GovernanceUnavailable, "check_failed"),
    "no answer": (_on_exa(None), GovernanceUnavailable, "check_failed"),
}


@pytest.mark.parametrize("stop", list(STOPS))
@pytest.mark.parametrize("provider", ["auto", "exa"])
def test_a_refusal_before_any_backend_istold(monkeypatch: pytest.MonkeyPatch, stop: str, provider: str) -> None:
    calls = fake_backends(monkeypatch)
    admit, error, outcome = STOPS[stop]
    sync: list[GovernanceEvent] = []
    awaited: list[GovernanceEvent] = []
    with attempt_hooks(admit=admit):
        with governance_events(sync.append), pytest.raises(error):
            WebRouter(provider_config=CHAIN).search("q", provider=provider)
        with governance_events(awaited.append), pytest.raises(error):
            asyncio.run(AsyncWebRouter(provider_config=CHAIN).search("q", provider=provider))
    assert calls.exa == [] and calls.tavily == []
    for events in (sync, awaited):
        assert told(events) == [(outcome, "exa"), (outcome, None)]
        assert (events[-1].attempts, events[-1].error) == (0, error.__name__)
        assert "secret" not in str([asdict(event) for event in events])


def test_a_chain_tells_each_attempt_and_how_the_call_ended(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch, 500)
    events: list[GovernanceEvent] = []
    with governance_events(events.append):
        response = WebRouter(provider_config=CHAIN).search("a private question")
    assert told(events) == [("admitted", "exa"), ("admitted", "tavily"), ("completed", None)]
    assert events[-1].attempts == 2 and events[-1].error is None and {event.tool for event in events} == {"search"}
    assert len({event.call_id for event in events}) == 1
    assert len({event.attempt_id for event in events}) == 3 and events[-1].attempt_id is None
    assert response.decision is None, "listening changes nothing on the response"


def test_a_failed_call_is_told_by_its_code(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch, 503)
    events: list[GovernanceEvent] = []
    with governance_events(events.append), pytest.raises(ProviderError):
        WebRouter(provider_config=CHAIN).search("q", provider="exa")
    assert told(events) == [("admitted", "exa"), ("failed", None)] and events[-1].error == "503"


def test_every_candidate_skipped_leaves_a_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    events: list[GovernanceEvent] = []
    admit = attempt_hooks(admit=lambda attempt: False)
    with governance_events(events.append), admit, pytest.raises(AllProvidersFailedError):
        WebRouter(provider_config=CHAIN).search("q")
    assert told(events) == [("skipped", "exa"), ("skipped", "tavily"), ("failed", None)]
    assert events[-1].attempts == 0


@pytest.mark.parametrize("provider", ["auto", "exa"])
def test_a_candidate_the_budget_refuses_is_told_apart(monkeypatch: pytest.MonkeyPatch, provider: str) -> None:
    fake_backends(monkeypatch)
    events: list[GovernanceEvent] = []
    with governance_events(events.append), pytest.raises(BudgetExceededError):
        WebRouter(provider_config=CHAIN).search("q", provider=provider, budget=Budget(max_cost_usd=0.0))
    assert {event.outcome for event in events[:-1]} == {"over_budget"}
    assert (events[-1].outcome, events[-1].attempts) == ("failed", 0)


def test_a_candidate_skipped_before_ranking_is_told_once(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_backends(monkeypatch)
    events: list[GovernanceEvent] = []
    with governance_events(events.append), attempt_hooks(admit=lambda attempt: attempt.provider != "exa"):
        routed(TAVILY).search("q")
    skips = [(event.provider, event.mode) for event in events if event.outcome == "skipped"]
    assert ("exa", None) in skips and ("exa", "exa-instant") in skips and len(skips) == len(set(skips))
    assert told(events)[-2:] == [("admitted", "tavily"), ("completed", None)]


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


@pytest.mark.parametrize("text", ["what a user asked", "https://example.com/private", "x" * 129])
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


def test_a_broken_sink_costs_nothing(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    fake_backends(monkeypatch)
    events: list[GovernanceEvent] = []

    def broken(event: GovernanceEvent) -> None:
        raise ValueError("disk at /private/path is full")

    with caplog.at_level(logging.WARNING), governance_events(broken), governance_events(events.append):
        assert WebRouter(provider_config=CHAIN).search("q").provider == "exa"
    assert told(events) == [("admitted", "exa"), ("completed", None)]
    assert "ValueError" in caplog.text and "/private/path" not in caplog.text
