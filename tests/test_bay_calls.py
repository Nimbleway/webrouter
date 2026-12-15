"""The Bay hook around a library call: its time limit, what a router changed, and odd input. Offline."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from tests.bay_helpers import bay, search, with_fake
from tests.decider_helpers import respond, serve
from web_router import PolicyError, WebRouter
from web_router.hooks_bay import BayHook
from web_router.providers._deadline import call_deadline
from web_router.routing._runner import _on_private_loop


@pytest.fixture(autouse=True)
def _fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from with_fake(monkeypatch)


def test_a_short_time_limit_does_not_cut_the_checks(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, bay())
    with call_deadline(0.5):
        search()
    assert [r.extensions["timeout"]["read"] for r in server.requests] == [2.0, 2.0]


def test_the_query_check_sees_the_options_a_router_set(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, bay())
    prepared = WebRouter._prepared

    def routed(self: Any, *args: Any) -> Any:
        route, request, record = prepared(self, *args)
        return route, request.model_copy(update={"query": "set by the router"}), record

    monkeypatch.setattr(WebRouter, "_prepared", routed)
    search()
    assert [server.body(i)["input"]["query"] for i in range(2)] == ["patient MRN 448120", "set by the router"]


def test_a_query_too_big_for_bay_is_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, lambda req: respond({}, status=413))
    with pytest.raises(PolicyError, match="too large for Bay to check"):
        search("x" * 100_000)


def test_a_nan_option_is_checked_not_crashed_on(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, bay())
    with WebRouter("fake", hooks=[BayHook.from_env()]) as router:
        router.search("q", provider_options={"ratio": float("nan")})
    assert server.body(0)["input"]["provider_options"] == {"ratio": "NaN"}


def _slow_deny() -> Any:
    async def slow(req: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return respond({"decision": "deny"})

    return slow


def test_a_check_stops_waiting_at_its_timeout(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    serve(monkeypatch, _slow_deny())
    monkeypatch.setattr("web_router.hooks_bay.BAY_TIMEOUT_S", 0.01)
    response = search()
    assert len(response.results) == 2 and "no whole answer in time" in caplog.text


def test_a_sync_check_does_not_need_the_routers_shared_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, bay())

    async def inside() -> int:
        return len(search().results)

    assert _on_private_loop(inside()).result(timeout=5) == 2
