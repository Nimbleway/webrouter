"""A hook checks each backend a call would send to: a refused one is never sent anything, a fallback included."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any

import pytest

from tests.conftest import FakeProvider
from tests.hook_helpers import Refuser
from tests.max_extract.conftest import URL, _member, _Recorder
from tests.routing_helpers import Ranker
from web_router import AsyncWebRouter, PolicyError, PolicyUnavailableError, WebRouter
from web_router.exceptions import ProviderError
from web_router.hooks import PolicyCall
from web_router.registry import register_provider, unregister_extract_provider, unregister_provider
from web_router.routing import isolated_check
from web_router.types import SearchRequest, SearchResponse, SearchResult


@dataclass
class Sent:
    """The backends that were sent a request, in order."""

    to: list[str] = field(default_factory=list)


def _backend(sent: Sent, name: str, *, fails: bool = False) -> type:
    class Backend(FakeProvider):
        def _respond(self, request: SearchRequest) -> SearchResponse:
            sent.to.append(name)
            if fails:
                raise ProviderError(name, "rate limited")
            return SearchResponse(
                provider=name, query=request.query, results=[SearchResult(url=f"https://{name}.example")]
            )

    Backend.name = name
    return Backend


@pytest.fixture
def sent() -> Iterator[Sent]:
    seen = Sent()
    for name, fails in (("down", True), ("open", False), ("closed", False)):
        register_provider(name, _backend(seen, name, fails=fails))
    yield seen
    for name in ("down", "open", "closed"):
        unregister_provider(name)


@dataclass
class NoClosed(Refuser):
    """Refuses each attempt on the ``closed`` backend."""

    async def before_call(self, call: PolicyCall) -> None:
        self.calls.append(call)
        if call.data.get("provider") == "closed":
            raise PolicyError("closed is not allowed")


CASES = [
    pytest.param({"provider": "closed"}, ["closed"], id="named"),
    pytest.param({"provider_config": {"auto": {"chain": ["down", "closed"]}}}, ["down", "closed"], id="fallback"),
    pytest.param({"provider_config": {"auto": {"chain": ["closed", "open"]}}}, ["closed", "open"], id="first"),
]


async def _call(asynchronous: bool, options: dict[str, Any], hook: NoClosed, method: str = "search", *args: Any) -> Any:
    """``method`` on a router with ``hook``, the sync router on a worker thread."""
    provider, config = options.get("provider", "auto"), options.get("provider_config")
    args = args or ("q",)
    if asynchronous:
        async with AsyncWebRouter(provider, provider_config=config, hooks=[hook]) as router:
            return await getattr(router, method)(*args)

    def run() -> Any:
        with WebRouter(provider, provider_config=config, hooks=[hook]) as router:
            return getattr(router, method)(*args)

    return await asyncio.to_thread(run)


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
@pytest.mark.parametrize(("options", "chain"), CASES)
async def test_a_refused_backend_is_never_sent_the_call(
    sent: Sent, asynchronous: bool, options: dict[str, Any], chain: list[str]
) -> None:
    hook = NoClosed()
    with pytest.raises(PolicyError, match="closed is not allowed"):
        await _call(asynchronous, options, hook)
    assert "closed" not in sent.to
    assert {call.data["provider"] for call in hook.calls} <= set(chain)
    assert {call.id for call in hook.calls} == {hook.calls[0].id}  # each attempt checked under the call's id


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_each_fallback_is_checked_before_it_is_sent(sent: Sent, asynchronous: bool) -> None:
    hook = NoClosed()
    response = await _call(asynchronous, {"provider_config": {"auto": {"chain": ["down", "open"]}}}, hook)
    assert response.provider == "open" and sent.to == ["down", "open"]
    checked = [call.data["provider"] for call in hook.calls]
    assert checked.index("open") > checked.index("down")  # the fallback is checked before it is sent
    assert all(call.method == "search" and call.data["query"] == "q" for call in hook.calls)


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_max_checks_each_member_and_stops_before_a_refused_one(asynchronous: bool) -> None:
    members, hook = _Recorder(), NoClosed()
    for name in ("open", "closed"):
        _member(members, name)
    options = {"provider": "max", "provider_config": {"max": {"chain": ["open", "closed"]}}}
    try:
        with pytest.raises(PolicyError):
            await _call(asynchronous, options, hook, "extract", URL)
    finally:
        for name in members.registered:
            unregister_extract_provider(name)
    assert "closed" not in members.started
    assert {call.data["provider"] for call in hook.calls} <= {"max", "open", "closed"}


def test_an_allowed_request_is_not_checked_twice_for_the_same_backend(sent: Sent) -> None:
    hook = NoClosed()
    config = {"auto": {"chain": ["open"]}}
    with WebRouter(provider_config=config, router=Ranker("open"), hooks=[hook]) as router:  # ranked, then sent
        router.search("q")
    assert [call.data["provider"] for call in hook.calls] == ["open"]


@pytest.mark.parametrize("fail_open", [False, True])
def test_a_check_still_running_counts_as_no_answer(
    sent: Sent, monkeypatch: pytest.MonkeyPatch, fail_open: bool, caplog: pytest.LogCaptureFixture
) -> None:
    class Slow(NoClosed):
        async def before_call(self, call: PolicyCall) -> None:
            await asyncio.sleep(1)

    monkeypatch.setattr(isolated_check, "CHECK_TIMEOUT_S", 0.05)
    with WebRouter("open", hooks=[Slow(fail_open=fail_open)]) as router:
        if not fail_open:
            with pytest.raises(PolicyUnavailableError, match="did not answer"):
                router.search("q")
            assert sent.to == []
            return
        assert router.search("q").provider == "open"
    assert "did not answer, so the call goes through" in caplog.text
