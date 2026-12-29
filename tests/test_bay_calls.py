"""The Bay hook around a library call: its time limit, what a router changed, and odd input. Offline."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import pytest

from tests.bay_helpers import AUTO, TwoResults, bay, search, with_fake
from tests.decider_helpers import respond, serve
from tests.routing_helpers import Ranker
from web_router import DeadlineExceededError, PolicyError, WebRouter
from web_router.hooks_bay import BayHook
from web_router.providers._deadline import call_deadline
from web_router.routing._runner import _on_private_loop


@pytest.fixture(autouse=True)
def _fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    yield from with_fake(monkeypatch)


def test_each_check_gets_its_own_two_seconds(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, bay())
    with call_deadline(0.5):
        search()
    assert [r.extensions["timeout"]["read"] for r in server.requests] == [2.0, 2.0]


@pytest.mark.parametrize("fail_open", [False, True])
def test_a_query_check_that_outlasts_the_call_ends_it_unsent(monkeypatch: pytest.MonkeyPatch, fail_open: bool) -> None:
    sent: list[Any] = []
    monkeypatch.setattr(TwoResults, "_respond", lambda self, request: sent.append(request))
    serve(monkeypatch, lambda req: time.sleep(0.5) or respond({"decision": "allow"}))
    with call_deadline(0.1), pytest.raises(DeadlineExceededError):
        search(fail_open=fail_open)
    assert sent == []


@pytest.mark.parametrize(
    ("router", "seen"),
    [(None, ["set by the budget"]), (Ranker("fake"), ["patient MRN 448120", "set by the budget"])],
    ids=["no-router-checked-once", "checked-before-the-router-reads-it"],
)
def test_the_query_check_sees_the_options_a_router_or_budget_set(
    monkeypatch: pytest.MonkeyPatch, router: Any, seen: list[str]
) -> None:
    server = serve(monkeypatch, bay())
    prepared = WebRouter._prepared

    def changed(self: Any, *args: Any) -> Any:
        route, request, record = prepared(self, *args)
        return route, request.model_copy(update={"query": "set by the budget"}), record

    monkeypatch.setattr(WebRouter, "_prepared", changed)
    with WebRouter(provider_config=AUTO, router=router, hooks=[BayHook.from_env()]) as web:
        web.search("patient MRN 448120")
    queries = [
        server.body(i)["input"]["query"] for i in range(len(server.requests)) if server.body(i)["check"] == "query"
    ]
    assert queries == seen


def test_a_query_too_big_for_bay_is_blocked(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, lambda req: respond({}, status=413))
    with pytest.raises(PolicyError, match="too large for Bay to check"):
        search("x" * 100_000)


def test_a_nan_option_is_checked_not_crashed_on(monkeypatch: pytest.MonkeyPatch) -> None:
    server = serve(monkeypatch, bay())
    with WebRouter("fake", hooks=[BayHook.from_env()]) as router:
        router.search("q", provider_options={"ratio": float("nan")})
    assert server.body(0)["input"]["provider_options"] == {"ratio": "NaN"}


def test_a_sync_check_does_not_need_the_routers_shared_loop(monkeypatch: pytest.MonkeyPatch) -> None:
    serve(monkeypatch, bay())

    async def inside() -> int:
        return len(search().results)

    assert _on_private_loop(inside()).result(timeout=5) == 2


@pytest.mark.parametrize("name", ["provider_options", "vendor_options"])
def test_a_backends_own_options_reach_the_query_check_as_written(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    server = serve(monkeypatch, bay())
    with WebRouter("fake", hooks=[BayHook.from_env()]) as web:
        web.search("q", **{name: {"category": "news"}})
    queries = [server.body(i)["input"] for i in range(len(server.requests)) if server.body(i)["check"] == "query"]
    assert [query["provider_options"] for query in queries] == [{"category": "news"}]
