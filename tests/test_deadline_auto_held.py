"""Per-call deadlines under an async ``auto``: what a call cut off returns, raises and reports."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import FakeAnswerProvider, FakeExtractProvider
from tests.deadline_helpers import (
    DEADLINE,
    TINY,
    _Calls,
    _empty_member,
    _never_member,
    calls_fixture,  # noqa: F401  the ``calls`` fixture
)
from web_router import AsyncWebRouter
from web_router.exceptions import DeadlineExceededError
from web_router.providers._deadline import _within, call_deadline, current_deadline
from web_router.providers._in_flight import tracking
from web_router.providers.auto import AutoExtractProvider, AutoProvider
from web_router.providers.auto_answer import AutoAnswerProvider
from web_router.registry import register_extract_provider, unregister_extract_provider
from web_router.registry_answer import register_answer_provider, unregister_answer_provider
from web_router.routing import AttemptResult, attempt_hooks
from web_router.types import ExtractedDocument, ExtractRequest, ExtractResponse, SearchRequest
from web_router.types_answer import AnswerRequest, AnswerResponse


async def test_async_auto_returns_the_empty_answer_it_holds_at_the_deadline_and_records_the_member_cut_off(
    calls: _Calls,
) -> None:
    _empty_member(calls, "empty")
    _never_member(calls, "never")

    async with AsyncWebRouter(provider_config={"auto": {"chain": ["empty", "never"]}}, hop_timeout=False) as router:
        response = await router.search("q", data_apis=False, timeout=0.5)

    assert (response.provider, response.results) == ("empty", [])
    assert response.decision is not None
    assert [(hop.id, hop.error) for hop in response.decision.hops] == [("search:never", "DeadlineExceededError")]


async def test_async_auto_reports_the_member_cut_off_with_nothing_held_as_failed(calls: _Calls) -> None:
    _never_member(calls, "never")
    results: list[AttemptResult] = []
    config = {"auto": {"chain": {"search": ["never"]}}}

    async with AsyncWebRouter(provider_config=config) as router:
        with attempt_hooks(on_result=results.append), call_deadline(0.5), pytest.raises(DeadlineExceededError):
            await router.search("q", data_apis=False)

    assert [(result.provider, result.error) for result in results] == [("never", "DeadlineExceededError")]


async def test_a_deadline_timer_that_fires_a_clock_tick_early_still_returns_the_empty_answer_held(
    calls: _Calls,
) -> None:
    _empty_member(calls, "empty")
    _never_member(calls, "never")
    provider = AutoProvider(chain=(("empty", {}), ("never", {})))
    early: Any = SimpleNamespace(left=lambda: TINY)  # time is still left when the timer fires, as on a coarse clock

    with call_deadline(DEADLINE), tracking():
        response = await _within(early, provider._asearch(SearchRequest(query="q")))

    assert (response.provider, response.results) == ("empty", [])


async def test_a_caller_cancelling_an_async_call_that_holds_an_empty_answer_still_cancels_it(calls: _Calls) -> None:
    waiting = asyncio.Event()
    _empty_member(calls, "empty")
    _never_member(calls, "never", waiting)
    provider = AutoProvider(chain=(("empty", {}), ("never", {})))

    with call_deadline(DEADLINE):
        call = asyncio.create_task(provider.asearch(SearchRequest(query="q")))
        await asyncio.wait_for(waiting.wait(), 2)
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call


async def test_a_caller_cancel_that_lands_after_the_deadline_is_not_reported_as_the_deadline(calls: _Calls) -> None:
    waiting = asyncio.Event()
    _never_member(calls, "never", waiting)
    results: list[AttemptResult] = []
    config = {"auto": {"chain": {"search": ["never"]}}}

    async with AsyncWebRouter(provider_config=config) as router:
        with attempt_hooks(on_result=results.append), call_deadline(0.5):
            call = asyncio.create_task(router.search("q", data_apis=False))
            await asyncio.wait_for(waiting.wait(), 2)
            deadline = current_deadline()
            assert deadline is not None and deadline.left() > 0
            call.cancel()
            time.sleep(deadline.left() + 0.01)  # hold the event loop, so the cancellation lands late
            with pytest.raises(asyncio.CancelledError):
                await call

    assert [(result.provider, result.error) for result in results] == [("never", "CancelledError")]


async def test_an_async_answer_returns_the_empty_answer_it_holds_at_the_deadline() -> None:
    class Empty(FakeAnswerProvider):
        name = "empty"

        async def _aanswer(self, request: AnswerRequest) -> AnswerResponse:
            return AnswerResponse(provider="empty", query=request.query, answer="")

    class Never(FakeAnswerProvider):
        name = "never"

        async def _aanswer(self, request: AnswerRequest) -> AnswerResponse:
            await asyncio.sleep(30)
            raise AssertionError  # pragma: no cover

    for cls in (Empty, Never):
        register_answer_provider(cls.name, cls)
    try:
        with call_deadline(TINY):
            response = await AutoAnswerProvider(chain=(("empty", {}), ("never", {}))).aanswer(AnswerRequest(query="q"))
    finally:
        for cls in (Empty, Never):
            unregister_answer_provider(cls.name)

    assert (response.provider, response.answer) == ("empty", "")


async def test_an_async_extract_cut_off_after_a_blank_page_returns_that_page() -> None:
    class Blank(FakeExtractProvider):
        name = "blank"

        async def _aextract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
            pages = [ExtractedDocument(url=url, content="", format="markdown") for url in urls]
            return ExtractResponse(provider="blank", documents=pages)

    class Never(FakeExtractProvider):
        name = "never"

        async def _aextract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
            await asyncio.sleep(30)
            raise AssertionError  # pragma: no cover

    for cls in (Blank, Never):
        register_extract_provider(cls.name, cls)
    try:
        with call_deadline(TINY):
            response = await AutoExtractProvider(chain=(("blank", {}), ("never", {}))).aextract(
                ExtractRequest(urls=["https://a.test"])
            )
    finally:
        for cls in (Blank, Never):
            unregister_extract_provider(cls.name)

    assert (response.provider, [page.content for page in response.documents], response.failures) == ("blank", [""], [])
