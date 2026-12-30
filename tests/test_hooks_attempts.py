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
from web_router import AsyncWebRouter, PolicyError, WebRouter
from web_router.exceptions import ProviderError
from web_router.hooks import PolicyCall
from web_router.registry import register_provider, unregister_extract_provider, unregister_provider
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


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_a_plan_prompt_no_candidate_carries_is_checked_before_the_router_reads_it(
    fake_extract_provider: object, asynchronous: bool
) -> None:
    ranker, hooks = Ranker("fake"), [Refuser(word="password")]
    config = {"auto": {"chain": ["fake"]}, "fake": {}}
    prompt = "read https://example.com/a and log in with password hunter2"
    with pytest.raises(PolicyError):
        if asynchronous:
            async with AsyncWebRouter(provider_config=config, router=ranker, hooks=hooks) as router:
                await router.plan(prompt, tool="extract")
        else:
            with WebRouter(provider_config=config, router=ranker, hooks=hooks) as router:
                await asyncio.to_thread(router.plan, prompt, tool="extract")
    assert ranker.seen == []
    assert len({call.id for call in hooks[0].calls}) == 1  # the candidate's check and the prompt's: one call


@pytest.mark.parametrize("asynchronous", [False, True])
async def test_a_goal_ranked_plan_sends_its_prompt_to_no_method_check(
    fake_extract_provider: object, asynchronous: bool
) -> None:
    hook, config = Refuser(word="never said"), {"auto": {"chain": ["fake"]}, "fake": {}}
    prompt = "read https://example.com/a"
    if asynchronous:
        async with AsyncWebRouter(provider_config=config, hooks=[hook]) as router:
            await router.plan(prompt, tool="extract", optimize_for="cost")
    else:
        with WebRouter(provider_config=config, hooks=[hook]) as router:
            await asyncio.to_thread(router.plan, prompt, tool="extract", optimize_for="cost")
    assert [call.data for call in hook.calls if "prompt" in call.data] == []  # the goal ranks on this machine
