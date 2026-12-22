"""Governance events off the ``auto`` chain: each member ``max`` starts, and a ``live_data`` run.

Offline: every backend is a fake. Here beside the ``members`` fixture ``max`` needs.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from tests.governance.events_helpers import told
from tests.max_extract.conftest import URL, _member, _Recorder
from web_router import AsyncWebRouter, Budget, GovernanceError, SharedBudget, WebRouter
from web_router.governance import GovernanceEvent, governance_events
from web_router.routing import attempt_hooks

INPUTS = {"url": "https://example.com/p/1"}


@pytest.mark.parametrize("hedge", [None, 30.0])
def test_max_tells_the_members_it_starts_and_the_ones_refused(members: _Recorder, hedge: float | None) -> None:
    for name in ("one", "two", "three"):
        _member(members, name)
    config = {"max": {"chain": {"extract": ["one", "two", "three"]}, "hedge": hedge}}
    started = ["one"] if hedge else ["one", "three"]
    for cls in (WebRouter, AsyncWebRouter):
        events: list[GovernanceEvent] = []
        with governance_events(events.append), attempt_hooks(admit=lambda attempt: attempt.provider != "two"):
            answered: Any = cls(provider_config=config).extract(URL, provider="max")
            if asyncio.iscoroutine(answered):
                asyncio.run(answered)
        assert told(events) == [
            ("admitted", "max"),
            ("skipped", "two"),
            *(("admitted", name) for name in started),
            ("completed", None),
        ]
        assert events[-1].attempts == 1 + len(started) and len({event.call_id for event in events}) == 1


@pytest.mark.parametrize("refused", [True, False])
def test_a_live_data_run_istold(fake_live_data_provider: Any, refused: bool) -> None:
    events: list[GovernanceEvent] = []
    with governance_events(events.append), attempt_hooks(admit=lambda attempt: not refused):
        for run in (WebRouter().live_data, AsyncWebRouter().live_data):
            try:
                answered = run("books_pdp", INPUTS, provider="fake")
                if asyncio.iscoroutine(answered):
                    asyncio.run(answered)
            except GovernanceError:
                assert refused
    one = [("skipped", "fake"), ("refused", None)] if refused else [("admitted", "fake"), ("completed", None)]
    assert told(events) == one * 2 and {event.tool for event in events} == {"live_data"}


def test_listening_to_a_live_data_run_charges_no_shared_budget(fake_live_data_provider: Any) -> None:
    events: list[GovernanceEvent] = []
    with SharedBudget(Budget(max_cost_usd=0.0)), governance_events(events.append):
        assert WebRouter().live_data("books_pdp", INPUTS, provider="fake").records
    assert told(events) == [("admitted", "fake"), ("completed", None)]
