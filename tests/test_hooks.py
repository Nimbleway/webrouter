"""Policy hooks on library calls, with a hook that is not Bay: passed in code, run in order, refusing or filtering."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from typing import Any

import pytest

from tests.bay_helpers import TwoResults
from tests.hook_helpers import Refuser
from web_router import AsyncWebRouter, PolicyError, PolicyUnavailableError, WebRouter
from web_router.hooks import acheck_prompt, acheck_response, policy_call
from web_router.registry import register_provider, unregister_provider
from web_router.types import ExtractedDocument, ExtractResponse


@pytest.fixture(autouse=True)
def _fake() -> Iterator[None]:
    register_provider("fake", TwoResults)
    yield
    unregister_provider("fake")


def test_a_hook_refuses_a_call_before_it_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    ran: list[Any] = []
    monkeypatch.setattr(TwoResults, "_respond", lambda self, request: ran.append(request))
    with WebRouter("fake", hooks=[Refuser()]) as router, pytest.raises(PolicyError, match="secret in the call"):
        router.search("a secret")
    assert ran == []


def test_a_hook_sees_the_method_the_request_and_its_urls() -> None:
    hook = Refuser()
    with WebRouter("fake", hooks=[hook]) as router:
        router.search("read https://a.example/x and https://b.example")
    call = hook.calls[0]
    assert call.method == "search" and call.data["query"].startswith("read")
    assert call.urls == ("https://a.example/x", "https://b.example")


async def test_a_hook_filters_a_response_and_raw_goes() -> None:
    async with AsyncWebRouter("fake", hooks=[Refuser("page 0")]) as router:
        response = await router.search("q")
    assert [r.title for r in response.results] == ["T1"] and response.raw is None


def test_hooks_run_in_order_each_reading_what_the_one_before_kept() -> None:
    seen: list[int] = []

    class Counter(Refuser):
        async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any] | None:
            seen.append(len(response["results"]))
            return await super().after_call(call, response)

    with WebRouter("fake", hooks=[Counter("page 0"), Counter("page 1")]) as router:
        assert router.search("q").results == []
    assert seen == [2, 1]


def test_no_hook_leaves_the_response_as_it_was() -> None:
    with WebRouter("fake") as router:
        response = router.search("a secret")
    assert len(response.results) == 2 and response.raw == {"from": "vendor"}


class Silent(Refuser):
    async def before_call(self, call: Any) -> None:
        raise PolicyUnavailableError("timed out")


@pytest.mark.parametrize("fail_open", [False, True])
def test_a_hook_with_no_answer_refuses_unless_it_fails_open(fail_open: bool, caplog: pytest.LogCaptureFixture) -> None:
    with WebRouter("fake", hooks=[Silent(fail_open=fail_open)]) as router:
        if not fail_open:
            with pytest.raises(PolicyUnavailableError, match="did not answer"):
                router.search("q")
            return
        assert len(router.search("q").results) == 2
    assert "did not answer, so the call goes through: timed out" in caplog.text


async def test_an_extract_whose_every_page_a_hook_removed_raises() -> None:
    class DropPages(Refuser):
        async def after_call(self, call: Any, response: dict[str, Any]) -> dict[str, Any] | None:
            return {**response, "documents": []}

    response = ExtractResponse(provider="fake", documents=[ExtractedDocument(url="https://a.example")])
    with pytest.raises(PolicyError, match="every page was removed"):
        await acheck_response([DropPages()], policy_call("extract", {}), response)


def test_a_url_is_found_as_written_whatever_follows_it() -> None:
    call = policy_call("search", {"query": 'read https://a.example/x\nthen "https://b.example/y"'})
    assert call.urls == ("https://a.example/x", "https://b.example/y")


async def test_a_refused_prompt_stops_the_other_methods_checks() -> None:
    stopped: list[str] = []

    class Slow(Refuser):
        async def before_call(self, call: Any) -> None:
            if call.method == "search":
                raise PolicyError("no")
            try:
                await asyncio.sleep(5)
            except asyncio.CancelledError:
                stopped.append(call.method)
                raise

    with pytest.raises(PolicyError):
        await acheck_prompt((Slow(),), ["search", "extract"], "a prompt")
    await asyncio.sleep(0)
    assert stopped == ["extract"]
