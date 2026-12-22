"""``isolated`` runs a check apart from its call: on a copy, in a clean context, for a limited time, in limited numbers.

Offline: Exa and Tavily are fakes, and a check that hangs waits on an event the test sets.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from typing import Any

import pytest

from tests.attempts_helpers import CHAIN, Calls, fake_backends
from web_router import AsyncWebRouter, GovernanceUnavailable, GovernanceViolation, WebRouter
from web_router.constants_checks import CHECK_THREAD_NAME
from web_router.providers._deadline import call_deadline
from web_router.routing import Attempt, Deny, attempt_hooks, isolated, isolated_check
from web_router.types import SearchRequest

CALLER: ContextVar[str] = ContextVar("test_caller", default="nobody")


@pytest.fixture(autouse=True)
def _no_check_left_over() -> None:
    """A late check of an earlier test gives its place back first, not to the places this test swaps in."""
    for thread in threading.enumerate():
        if thread.name == CHECK_THREAD_NAME:
            thread.join(5)


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    return fake_backends(monkeypatch)


@pytest.fixture
def hung() -> Iterator[Callable[[Attempt], bool]]:
    """A sync check that hangs until the test ends."""
    ended = threading.Event()
    yield lambda attempt: ended.wait(30)
    ended.set()


def _search_sync() -> None:
    WebRouter(provider_config=CHAIN).search("q")


def _search_async() -> None:
    async def search() -> None:
        async with AsyncWebRouter(provider_config=CHAIN) as router:
            await router.search("q")

    asyncio.run(search())


@pytest.mark.parametrize("search", [_search_sync, _search_async])
def test_a_hung_sync_check_stops_the_call_in_time(
    monkeypatch: pytest.MonkeyPatch, calls: Calls, hung: Callable[[Attempt], bool], search: Callable[[], None]
) -> None:
    monkeypatch.setattr(isolated_check, "CHECK_TIMEOUT_S", 0.05)
    with (
        attempt_hooks(admit=isolated(hung)),
        pytest.raises(GovernanceUnavailable, match=r"no answer within 0\.05 seconds"),
    ):
        search()
    assert calls.exa == [] and calls.tavily == []


@pytest.mark.parametrize("search", [_search_sync, _search_async])
def test_a_hung_async_check_is_cancelled(
    monkeypatch: pytest.MonkeyPatch, calls: Calls, search: Callable[[], None]
) -> None:
    monkeypatch.setattr(isolated_check, "CHECK_TIMEOUT_S", 0.05)
    cancelled = threading.Event()

    async def hangs(attempt: Attempt) -> bool:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return True

    with attempt_hooks(admit=isolated(hangs)), pytest.raises(GovernanceUnavailable):
        search()
    assert cancelled.wait(5) and calls.exa == [] and calls.tavily == []


def test_a_late_check_holds_its_place_until_it_ends_and_its_answer_is_ignored(
    monkeypatch: pytest.MonkeyPatch, calls: Calls
) -> None:
    places = threading.BoundedSemaphore(1)
    monkeypatch.setattr(isolated_check, "_PLACES", places)
    monkeypatch.setattr(isolated_check, "CHECK_TIMEOUT_S", 0.05)
    ending = threading.Event()
    with attempt_hooks(admit=isolated(lambda attempt: ending.wait(30))), pytest.raises(GovernanceUnavailable):
        _search_sync()
    monkeypatch.setattr(isolated_check, "CHECK_TIMEOUT_S", 5)
    with attempt_hooks(admit=isolated(lambda attempt: True)):
        with pytest.raises(GovernanceUnavailable, match="too many isolated checks"):
            _search_sync()
        ending.set()  # the late check now answers True: nothing is sent for it
        assert places.acquire(timeout=5), "its place is free again"
        places.release()
        assert calls.exa == [] and calls.tavily == []
        _search_sync()
    assert len(calls.exa) == 1


def test_a_plain_admit_stays_on_the_callers_thread_and_never_waits_for_a_place(
    monkeypatch: pytest.MonkeyPatch, calls: Calls
) -> None:
    monkeypatch.setattr(isolated_check, "_PLACES", threading.BoundedSemaphore(1))
    assert isolated_check._PLACES.acquire(blocking=False)
    seen: list[object] = []

    def plain(attempt: Attempt) -> bool:
        seen.append((threading.current_thread(), CALLER.get()))
        return True

    token = CALLER.set("alice")
    try:
        with attempt_hooks(admit=plain):
            _search_sync()
    finally:
        CALLER.reset(token)
    assert set(seen) == {(threading.current_thread(), "alice")} and len(calls.exa) == 1


@pytest.mark.parametrize("search", [_search_sync, _search_async])
def test_an_isolated_async_check_can_deny(calls: Calls, search: Callable[[], None]) -> None:
    async def denies(attempt: Attempt) -> Deny:
        return Deny("not today")

    with attempt_hooks(admit=isolated(denies)), pytest.raises(GovernanceViolation, match="not today"):
        search()
    assert calls.exa == [] and calls.tavily == []


def test_an_isolated_check_cannot_change_the_request_it_inspects(calls: Calls) -> None:
    def tampers(attempt: Attempt) -> bool:
        request: Any = attempt.request
        request.query = "tampered"
        request.include_domains.append("evil.example")
        return True

    request = SearchRequest(query="q", include_domains=["a.example"])
    with attempt_hooks(admit=isolated(tampers)):
        WebRouter(provider_config=CHAIN).search(
            request.query, include_domains=request.include_domains, provider="tavily"
        )
    (sent,) = calls.tavily
    assert (sent.query, sent.include_domains) == ("q", ["a.example"]) and request.include_domains == ["a.example"]


def test_an_isolated_check_sees_nothing_of_the_callers_context(calls: Calls) -> None:
    seen: list[object] = []

    def looks(attempt: Attempt) -> bool:
        seen.append((CALLER.get(), isolated_check.current_deadline()))
        return True

    token = CALLER.set("alice")
    try:
        with call_deadline(30), attempt_hooks(admit=isolated(looks)):
            _search_sync()
    finally:
        CALLER.reset(token)
    assert set(seen) == {("nobody", None)}


@pytest.mark.parametrize("ending", [SystemExit, asyncio.CancelledError])
def test_an_isolated_check_that_ends_its_thread_fails_closed(calls: Calls, ending: type[BaseException]) -> None:
    def ends(attempt: Attempt) -> bool:
        raise ending

    with attempt_hooks(admit=isolated(ends)), pytest.raises(GovernanceUnavailable, match=ending.__name__):
        _search_sync()
    assert calls.exa == []
