"""A Tavily mode refused with a 400 reads as refused, and the next mode runs; a usage limit stops the backend.

Offline: Tavily's API is a mock transport; nothing is sent, and no key is real.
"""

from __future__ import annotations

import json

import httpx
import pytest

from tests.candidates_helpers import Shown, clear_keys, set_keys
from web_router import AllProvidersFailedError, Budget, RouteDecision, WebRouter

FAST, ULTRA = "search:tavily:tavily-fast", "search:tavily:tavily-ultra-fast"
ANSWER = {"results": [{"url": "https://t.example/", "title": "T", "content": "c"}]}


def _tavily(monkeypatch: pytest.MonkeyPatch, sent: list[str], *refusals: int) -> httpx.MockTransport:
    """Key Tavily; its API answers each search with the next status of ``refusals``, then with results."""
    set_keys(clear_keys(monkeypatch), "tavily")
    queue = list(refusals)

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content).get("search_depth"))
        if queue:
            return httpx.Response(queue.pop(0), json={"detail": {"error": "refused"}})
        return httpx.Response(200, json=ANSWER)

    return httpx.MockTransport(handle)


def _routed(transport: httpx.MockTransport) -> WebRouter:
    router = Shown(RouteDecision(attempts=[FAST, ULTRA]), route_modes=True)
    config = {"auto": {"chain": {"search": ["tavily"]}}, "tavily": {"transport": transport}}
    return WebRouter(provider_config=config, router=router)


def test_a_mode_tavily_refuses_is_taken_back_and_the_next_mode_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []
    with _routed(_tavily(monkeypatch, sent, 400)) as wr:
        response = wr.search("q", budget=Budget(max_cost_usd=1.0))
    record = response.decision
    assert sent == ["fast", "ultra-fast"] and record is not None
    assert [(hop.id, hop.error) for hop in record.hops or ()] == [(FAST, "400")], "refused, not backend_failed"
    assert record.estimated_cost_usd == pytest.approx(response.cost_usd or 0), "only the mode that ran is charged"


def test_a_usage_limit_still_stops_the_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    sent: list[str] = []
    with _routed(_tavily(monkeypatch, sent, 429)) as wr, pytest.raises(AllProvidersFailedError):
        wr.search("q")
    assert sent == ["fast"]
