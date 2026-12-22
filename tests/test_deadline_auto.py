"""Per-call deadlines under ``auto``: it tries a next member only while time is left, and spends what is left."""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

import pytest

from tests.conftest import FakeAnswerProvider, FakeExtractProvider, FakeProvider, FakeResearchProvider
from tests.deadline_helpers import DEADLINE, TINY, _Clock
from web_router import AsyncWebRouter
from web_router.exceptions import DeadlineExceededError, ProviderError, ResearchTimeoutError
from web_router.providers._deadline import _within, call_deadline, current_deadline, job_budget
from web_router.providers._in_flight import tracking
from web_router.providers.auto import AutoExtractProvider, AutoProvider
from web_router.providers.auto_answer import AutoAnswerProvider
from web_router.registry import (
    register_extract_provider,
    register_provider,
    unregister_extract_provider,
    unregister_provider,
)
from web_router.registry_answer import register_answer_provider, unregister_answer_provider
from web_router.routing import AttemptResult, attempt_hooks
from web_router.types import (
    ExtractedDocument,
    ExtractRequest,
    ExtractResponse,
    ResearchProgress,
    ResearchRequest,
    SearchRequest,
    SearchResponse,
)
from web_router.types_answer import AnswerRequest, AnswerResponse

# -- auto spends what is left ------------------------------------------------------


class _Calls:
    def __init__(self) -> None:
        self.started: list[tuple[str, float, float]] = []
        """(member, when it started, the timeout its request was given)."""
        self.names: list[str] = []


@pytest.fixture
def calls() -> Any:
    record = _Calls()
    yield record
    for name in record.names:
        unregister_provider(name)


def _hanging_member(calls: _Calls, clock: _Clock, name: str, *, own_timeout: float) -> None:
    """A search member that stalls until its request's timeout -- its own, clamped to the time left -- runs out."""

    class Member(FakeProvider):
        def _search(self, request: SearchRequest) -> SearchResponse:
            budget = job_budget(own_timeout)
            calls.started.append((name, clock.now, budget))
            clock.now += budget
            raise TimeoutError("read timed out")

    Member.name = name
    register_provider(name, Member)
    calls.names.append(name)


def _empty_member(calls: _Calls, name: str) -> None:
    class Member(FakeProvider):
        def _search(self, request: SearchRequest) -> SearchResponse:
            calls.started.append((name, 0.0, 0.0))
            return SearchResponse(provider=name, query=request.query, results=[])

        async def _asearch(self, request: SearchRequest) -> SearchResponse:
            return self._search(request)

    Member.name = name
    register_provider(name, Member)
    calls.names.append(name)


def _never_member(calls: _Calls, name: str, waiting: asyncio.Event | None = None) -> None:
    """An async search member that never answers; ``waiting`` is set once it was asked."""

    class Member(FakeProvider):
        async def _asearch(self, request: SearchRequest) -> SearchResponse:
            calls.started.append((name, 0.0, 0.0))
            if waiting is not None:
                waiting.set()
            await asyncio.sleep(30)
            raise AssertionError  # pragma: no cover

    Member.name = name
    register_provider(name, Member)
    calls.names.append(name)


def test_auto_tries_the_next_member_within_the_deadline_and_names_it_at_the_end(clock: _Clock, calls: _Calls) -> None:
    """A chain of three and a 3s deadline: the first hangs, the second starts before the deadline.

    No time is held back for later members: the first runs to its own 2s
    timeout, the second -- not the last, yet -- gets min(its timeout, what is
    left), and the third never starts, because nothing is left.
    """
    for name in ("first", "second", "third"):
        _hanging_member(calls, clock, name, own_timeout=2.0)
    provider = AutoProvider(chain=(("first", {}), ("second", {}), ("third", {})))

    with call_deadline(DEADLINE), pytest.raises(DeadlineExceededError) as caught:
        provider.search(SearchRequest(query="q"))

    assert calls.started == [("first", 0.0, 2.0), ("second", 2.0, 1.0)]
    assert caught.value.provider == "auto"
    message = str(caught.value)
    assert "3s deadline" in message
    assert "first:" in message and "second:" in message, "each member's reason is named"


def test_a_member_the_deadline_left_no_time_for_is_never_built_nor_named(clock: _Clock, calls: _Calls) -> None:
    """The first member fails on its own as the deadline arrives: the chain stops there, before building the next."""
    built: list[str] = []

    class Spends(FakeProvider):
        def _search(self, request: SearchRequest) -> SearchResponse:
            clock.now = DEADLINE
            raise ProviderError("spends", "upstream 503")

    class Next(FakeProvider):
        def __init__(self, **kwargs: Any) -> None:
            built.append("next")
            super().__init__(**kwargs)

    for name, cls in (("spends", Spends), ("next", Next)):
        cls.name = name
        register_provider(name, cls)
        calls.names.append(name)
    provider = AutoProvider(chain=(("spends", {}), ("next", {})))

    with call_deadline(DEADLINE), pytest.raises(DeadlineExceededError) as caught:
        provider.search(SearchRequest(query="q"))

    assert built == [], "no member is built once no time is left"
    message = str(caught.value)
    assert "spends: " in message and "upstream 503" in message
    assert "next" not in message, "a member that never started is not named as tried"


def test_the_last_member_gets_everything_that_remains(clock: _Clock, calls: _Calls) -> None:
    _hanging_member(calls, clock, "first", own_timeout=0.5)
    _hanging_member(calls, clock, "last", own_timeout=60.0)
    provider = AutoProvider(chain=(("first", {}), ("last", {})))

    with call_deadline(DEADLINE), pytest.raises(DeadlineExceededError):
        provider.search(SearchRequest(query="q"))

    assert calls.started == [("first", 0.0, 0.5), ("last", 0.5, DEADLINE - 0.5)]


def test_an_empty_answer_that_came_back_in_time_outranks_the_deadline(clock: _Clock, calls: _Calls) -> None:
    _empty_member(calls, "empty")
    _hanging_member(calls, clock, "slow", own_timeout=60.0)
    provider = AutoProvider(chain=(("empty", {}), ("slow", {})))

    with call_deadline(DEADLINE):
        response = provider.search(SearchRequest(query="q"))

    assert response.provider == "empty"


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


async def test_an_async_extract_cut_off_after_a_blank_page_still_reports_the_deadline() -> None:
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
        with call_deadline(TINY), pytest.raises(DeadlineExceededError):
            await AutoExtractProvider(chain=(("blank", {}), ("never", {}))).aextract(
                ExtractRequest(urls=["https://a.test"])
            )
    finally:
        for cls in (Blank, Never):
            unregister_extract_provider(cls.name)


async def test_async_auto_moves_on_and_stops_at_the_deadline(calls: _Calls) -> None:
    class Refuses(FakeProvider):
        async def _asearch(self, request: SearchRequest) -> SearchResponse:
            calls.started.append(("refuses", 0.0, 0.0))
            raise ProviderError("refuses", "rate limited")

    Refuses.name = "refuses"
    register_provider("refuses", Refuses)
    calls.names.append("refuses")
    _never_member(calls, "never")
    provider = AutoProvider(chain=(("refuses", {}), ("never", {})))

    with call_deadline(TINY), pytest.raises(DeadlineExceededError, match=r"0\.05s deadline"):
        await provider.asearch(SearchRequest(query="q"))

    assert [name for name, _, _ in calls.started] == ["refuses", "never"]


def test_a_members_own_shorter_timeout_is_its_failure_and_auto_moves_on(clock: _Clock, calls: _Calls) -> None:
    """0.4s left and a member whose own timeout is 0.1s: it timed out on its own, so the next member is tried."""
    from web_router.providers._deadline import call_budget

    class Quick(FakeProvider):
        def _search(self, request: SearchRequest) -> SearchResponse:
            budget = call_budget(0.1)
            calls.started.append(("quick", clock.now, budget))
            clock.now += budget
            raise TimeoutError("read timed out")

    class Answers(FakeProvider):
        def _search(self, request: SearchRequest) -> SearchResponse:
            calls.started.append(("answers", clock.now, 0.0))
            return super()._search(request)

    for name, cls in (("quick", Quick), ("answers", Answers)):
        cls.name = name
        register_provider(name, cls)
        calls.names.append(name)
    provider = AutoProvider(chain=(("quick", {}), ("answers", {})))

    with call_deadline(DEADLINE):
        clock.now = DEADLINE - 0.4
        response = provider.search(SearchRequest(query="q"))

    assert response.provider == "answers"
    assert [name for name, _, _ in calls.started] == ["quick", "answers"]
    assert calls.started[0][2] == pytest.approx(0.1), "the member's own timeout, not the time left, set the limit"


class _CutOffInPoll(FakeResearchProvider):
    polls_before_done = 10**6

    def _fetch(self, request: ResearchRequest, job_id: str) -> ResearchProgress:
        raise DeadlineExceededError(self.name, DEADLINE)


def test_a_poll_the_deadline_cuts_off_raises_researchs_timeout_with_the_runs_id() -> None:
    with call_deadline(600), pytest.raises(ResearchTimeoutError) as caught:
        _CutOffInPoll().research(ResearchRequest(query="q"), timeout=600)
    assert caught.value.job_id == "job-1", "the run started and bills: its id picks it back up"
