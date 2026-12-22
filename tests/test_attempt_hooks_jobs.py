"""Attempt hooks over a submitted job: its start is checked and reported, and its record is as without hooks.

Offline: the real Nimble research provider runs over the stubbed client the provider tests use.
"""

from __future__ import annotations

import pytest

from tests.candidates_helpers import clear_keys, set_keys
from tests.governance.events_helpers import told
from tests.providers._nimble_research_stub import research_run, stub_client
from web_router import GovernanceViolation, WebRouter
from web_router.governance import GovernanceEvent, governance_events
from web_router.providers.nimble import NimbleResearchProvider
from web_router.routing import AttemptResult, attempt_hooks

RESULT = {"run": research_run("completed"), "output": {"type": "text", "content": "a", "trust": None, "sources": []}}


@pytest.fixture
def wr(monkeypatch: pytest.MonkeyPatch) -> WebRouter:
    set_keys(clear_keys(monkeypatch), "nimble")
    provider = NimbleResearchProvider()
    stub_client(provider, started=research_run("completed"), result=RESULT)
    router = WebRouter()
    router._research_instances["nimble"] = provider
    return router


def test_a_refused_start_is_never_submitted(wr: WebRouter) -> None:
    results: list[AttemptResult] = []
    with attempt_hooks(admit=lambda attempt: False, on_result=results.append), pytest.raises(GovernanceViolation):
        wr.submit_research("q", provider="nimble", effort="low")
    assert results == []


def test_an_admitted_start_is_reported_and_its_record_is_unchanged(wr: WebRouter) -> None:
    plain = wr.submit_research("q", provider="nimble", effort="low").decision
    results: list[AttemptResult] = []
    with attempt_hooks(on_result=results.append):
        hooked = wr.submit_research("q", provider="nimble", effort="low").decision
    assert [r.id for r in results] == ["research:nimble"]
    drop = {"decision_id", "created_at"}
    assert (hooked and hooked.model_dump(exclude=drop)) == (plain and plain.model_dump(exclude=drop))


def test_a_start_is_told_to_the_event_sinks_and_its_record_is_unchanged(wr: WebRouter) -> None:
    plain = wr.submit_research("q", provider="nimble", effort="low").decision
    events: list[GovernanceEvent] = []
    with governance_events(events.append):
        heard = wr.submit_research("q", provider="nimble", effort="low").decision
    assert told(events) == [("admitted", "nimble"), ("completed", None)]
    drop = {"decision_id", "created_at"}
    assert (heard and heard.model_dump(exclude=drop)) == (plain and plain.model_dump(exclude=drop))
