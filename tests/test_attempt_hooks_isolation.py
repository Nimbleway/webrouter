"""An ``admit`` hook runs apart from its call: on a copy, in a clean context, for a limited time, in limited numbers.

Offline: Exa and Tavily are fakes, and a check that hangs waits on an event the test sets.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable, Iterator
from contextvars import ContextVar
from typing import Any

import pytest

from tests.attempts_helpers import CHAIN, Calls, fake_backends
from web_router import AsyncWebRouter, GovernanceUnavailable, WebRouter
from web_router.providers._deadline import call_deadline
from web_router.routing import Attempt, attempt_hooks, check_pool
from web_router.routing.check_pool import CheckPool
from web_router.types import SearchRequest

ATTEMPT = Attempt(tool="search", provider="exa", request=SearchRequest(query="q", include_domains=["a.example"]))
CALLER: ContextVar[str] = ContextVar("test_caller", default="nobody")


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
def test_a_hung_sync_admit_stops_the_call_in_time(
    monkeypatch: pytest.MonkeyPatch, calls: Calls, hung: Callable[[Attempt], bool], search: Callable[[], None]
) -> None:
    monkeypatch.setattr(check_pool, "CHECK_TIMEOUT_S", 0.05)
    with attempt_hooks(admit=hung), pytest.raises(GovernanceUnavailable, match=r"no answer within 0\.05 seconds"):
        search()
    assert calls.exa == [] and calls.tavily == []


@pytest.mark.parametrize("search", [_search_sync, _search_async])
def test_a_hung_async_admit_is_cancelled(
    monkeypatch: pytest.MonkeyPatch, calls: Calls, search: Callable[[], None]
) -> None:
    monkeypatch.setattr(check_pool, "CHECK_TIMEOUT_S", 0.05)
    cancelled = threading.Event()

    async def hangs(attempt: Attempt) -> bool:
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        return True

    with attempt_hooks(admit=hangs), pytest.raises(GovernanceUnavailable):
        search()
    assert cancelled.wait(5) and calls.exa == [] and calls.tavily == []


def test_the_calls_deadline_shortens_the_wait(hung: Callable[[Attempt], bool]) -> None:
    started = time.monotonic()
    with call_deadline(0.05), pytest.raises(GovernanceUnavailable):
        check_pool.ask(hung, ATTEMPT)
    assert time.monotonic() - started < 1.0, "well before the check's own two seconds"


def test_the_time_a_copy_takes_comes_out_of_a_checks_time(monkeypatch: pytest.MonkeyPatch) -> None:
    copying = [0.0]

    class SlowToCopy(SearchRequest):
        def __deepcopy__(self, memo: object = None) -> SlowToCopy:
            copying[0] += 10  # seconds, on the pool's clock only
            return self

    async def quick(attempt: Attempt) -> bool:
        return True

    monkeypatch.setattr(check_pool, "monotonic", lambda: time.monotonic() + copying[0])
    attempt = Attempt(tool="search", provider="exa", request=SlowToCopy(query="q"))
    with pytest.raises(GovernanceUnavailable):  # its two seconds went on the copy
        check_pool.ask(lambda attempt: time.sleep(0.2) or True, attempt)
    with pytest.raises(TimeoutError):  # and an async check is cancelled at the same moment
        CheckPool(1).start(quick, attempt, check_pool.monotonic() + 2).result(5)


def test_a_full_pool_refuses_at_once_and_a_finished_check_gives_its_place_back(
    monkeypatch: pytest.MonkeyPatch, calls: Calls
) -> None:
    monkeypatch.setattr(check_pool, "_ENFORCING", CheckPool(1))
    ended = threading.Event()
    held = check_pool._ENFORCING.start(lambda attempt: ended.wait(30), ATTEMPT, time.monotonic() + 30)
    with attempt_hooks(admit=lambda attempt: True):
        with pytest.raises(GovernanceUnavailable, match="too many checks"):
            _search_sync()
        assert calls.exa == []
        ended.set()
        held.result(5)
        _search_sync()
    assert len(calls.exa) == 1


def test_a_check_that_could_not_start_gives_its_place_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(check_pool, "_ENFORCING", CheckPool(1))
    uncopied = SearchRequest(query="q", provider_options={"lock": threading.Lock()})
    with pytest.raises(TypeError):
        check_pool.ask(lambda attempt: True, Attempt(tool="search", provider="exa", request=uncopied))
    assert check_pool.ask(lambda attempt: True, ATTEMPT) is True


def test_hung_shadow_checks_never_delay_an_enforcing_one(
    monkeypatch: pytest.MonkeyPatch, calls: Calls, hung: Callable[[Attempt], bool]
) -> None:
    monkeypatch.setattr(check_pool, "_SHADOW", CheckPool(1))
    monkeypatch.setattr(check_pool, "_ENFORCING", CheckPool(1))
    running = check_pool.shadow(hung, ATTEMPT)
    dropped = check_pool.shadow(hung, ATTEMPT)
    assert not running.done() and isinstance(dropped.exception(0), GovernanceUnavailable)
    with attempt_hooks(admit=lambda attempt: True):
        _search_sync()
    assert len(calls.exa) == 1 and not running.done()


def test_an_admit_cannot_change_the_request_it_inspects(calls: Calls) -> None:
    def tampers(attempt: Attempt) -> bool:
        request: Any = attempt.request
        request.query = "tampered"
        request.include_domains.append("evil.example")
        return True

    request = SearchRequest(query="q", include_domains=["a.example"])
    with attempt_hooks(admit=tampers):
        WebRouter(provider_config=CHAIN).search(
            request.query, include_domains=request.include_domains, provider="tavily"
        )
    (sent,) = calls.tavily
    assert (sent.query, sent.include_domains) == ("q", ["a.example"]) and request.include_domains == ["a.example"]


def test_an_admit_sees_nothing_of_the_callers_context(calls: Calls) -> None:
    seen: list[object] = []

    def looks(attempt: Attempt) -> bool:
        seen.append((CALLER.get(), check_pool.current_deadline()))
        return True

    token = CALLER.set("alice")
    try:
        with call_deadline(30), attempt_hooks(admit=looks):
            _search_sync()
    finally:
        CALLER.reset(token)
    assert set(seen) == {("nobody", None)}


@pytest.mark.parametrize("ending", [SystemExit, asyncio.CancelledError])
def test_an_admit_that_ends_its_thread_fails_closed(calls: Calls, ending: type[BaseException]) -> None:
    def ends(attempt: Attempt) -> bool:
        raise ending

    with attempt_hooks(admit=ends), pytest.raises(GovernanceUnavailable, match=ending.__name__):
        _search_sync()
    assert calls.exa == []
