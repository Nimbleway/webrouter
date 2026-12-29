"""A ``Deny`` on every path ``admit`` covers: before a router ranks the candidates, in ``live_data``.

Offline: Exa and Tavily, the live data vendor are all fakes; nothing is sent.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests._live_data_fake import FakeLiveDataProvider
from tests.attempts_helpers import CHAIN, TAVILY, fake_backends, routed
from tests.candidates_helpers import Shown
from web_router import AsyncWebRouter, GovernanceUnavailable, GovernanceViolation, RouteDecision, WebRouter
from web_router.routing import Attempt, Deny, attempt_hooks
from web_router.types_live_data import LiveDataRequest


def _deny(attempt: Attempt) -> bool | Deny:
    return Deny("blocked") if attempt.provider in {"tavily", "refused", "fake"} else True


def test_a_denial_before_ranking_stops_the_call_and_the_router_is_never_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = fake_backends(monkeypatch)
    shown = Shown(RouteDecision(attempts=[TAVILY]), route_modes=True)
    with attempt_hooks(admit=_deny), pytest.raises(GovernanceViolation):
        WebRouter(provider_config=CHAIN, router=shown).search("q")
    assert calls.exa == [] and calls.tavily == [] and shown.ids == []


async def test_the_async_router_stops_the_same_way(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = fake_backends(monkeypatch)
    async with routed(TAVILY, cls=AsyncWebRouter) as router:
        with attempt_hooks(admit=_deny), pytest.raises(GovernanceViolation):
            await router.search("q")
    assert calls.exa == [] and calls.tavily == []


def test_a_denied_live_data_run_never_runs(fake_live_data_provider: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[LiveDataRequest] = []
    monkeypatch.setattr(FakeLiveDataProvider, "run", lambda self, req: ran.append(req))
    with attempt_hooks(admit=_deny), pytest.raises(GovernanceViolation):
        WebRouter().live_data("books_pdp", {"url": "https://example.com/p/1"}, provider="fake")
    with attempt_hooks(admit=lambda attempt: None), pytest.raises(GovernanceUnavailable):  # type: ignore[arg-type,return-value]
        WebRouter().live_data("books_pdp", {"url": "https://example.com/p/1"}, provider="fake")
    assert ran == []
