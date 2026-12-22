"""An extract on ``auto`` or ``max`` keeps the pages it read when the call's deadline arrives, async as sync."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from typing import Any

import pytest

from tests.conftest import FakeExtractProvider
from web_router import AllProvidersFailedError, AsyncWebRouter, DeadlineExceededError, ProviderError, WebRouter
from web_router.providers._deadline import call_budget
from web_router.registry import register_extract_provider, unregister_extract_provider
from web_router.types import ExtractFailure, ExtractRequest, ExtractResponse

URLS = ["https://a.example/page", "https://b.example/page", "https://c.example/page"]
HANGS_ON = URLS[2]
MARGIN = 2.0
"""How long past its deadline a call may take on a busy machine; a backend that hangs takes far longer."""


class _Stalls(FakeExtractProvider):
    """Never answers for a URL in ``stalled``, as a request does until its read timeout, clamped to the time left."""

    stalled: tuple[str, ...] = tuple(URLS)
    hanging = 0
    cancelled = 0

    def _extract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        if set(urls) & set(self.stalled):
            time.sleep(call_budget(30))
            raise TimeoutError("read timed out")
        return self._respond(request, urls)

    async def _aextract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        if set(urls) & set(self.stalled):
            type(self).hanging += 1
            try:
                await asyncio.sleep(30)
            except asyncio.CancelledError:
                type(self).cancelled += 1
                raise
        return self._respond(request, urls)


class _OneByOne(_Stalls):
    name = "one-by-one"
    stalled = (HANGS_ON,)


class _Hang(_Stalls):
    name = "hang"


class _AtDeadline(FakeExtractProvider):
    """Holds its last URL until the test lets it answer."""

    name = "at-deadline"
    waiting: asyncio.Event
    answer: asyncio.Event

    async def _aextract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        if HANGS_ON in urls:
            self.waiting.set()
            await self.answer.wait()
        return self._respond(request, urls)


class _First(FakeExtractProvider):
    """Reads the first URL and fails the rest with an ``upstream`` failure, all in one call."""

    name = "first"
    batches_urls = True

    def _respond(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        failures = [ExtractFailure(url=url, error="upstream 503", kind="upstream") for url in urls[1:]]
        return super()._respond(request, urls[:1]).model_copy(update={"failures": failures})


class _Refuses(FakeExtractProvider):
    name = "refuses"

    def _respond(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        raise ProviderError(self.name, "HTTP 401", kind="auth")


class _Blank(FakeExtractProvider):
    name = "blank"

    def _respond(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        answer = super()._respond(request, urls)
        blank = [document.model_copy(update={"content": ""}) for document in answer.documents]
        return answer.model_copy(update={"documents": blank})


_BY_NAME: dict[str, type[_Stalls]] = {"one-by-one": _OneByOne, "hang": _Hang}


@pytest.fixture(scope="module", autouse=True)
def warm() -> None:
    """The first call in a process imports what a router needs, which would spend a short deadline."""
    register_extract_provider(_Blank.name, _Blank)
    for provider in ("auto", "max"):
        _sync(provider, ["blank"], URLS[:1], 30)
    unregister_extract_provider(_Blank.name)


@pytest.fixture(autouse=True)
def backends() -> Iterator[None]:
    members = (_OneByOne, _Hang, _First, _Blank, _AtDeadline, _Refuses)
    for stalls in _BY_NAME.values():
        stalls.hanging = stalls.cancelled = 0
    _AtDeadline.waiting, _AtDeadline.answer = asyncio.Event(), asyncio.Event()
    for member in members:
        register_extract_provider(member.name, member)
    yield
    for member in members:
        unregister_extract_provider(member.name)


def _options(chain: list[str]) -> dict[str, Any]:
    return {
        "provider_config": {"auto": {"chain": {"extract": chain}}, "max": {"chain": chain}},
        "hop_timeout": False,
    }


def _sync(provider: str, chain: list[str], urls: list[str], timeout: float) -> ExtractResponse:
    with WebRouter(**_options(chain)) as router:
        return router.extract(urls, provider=provider, timeout=timeout)


async def _all_hanging(backend: type[_Stalls]) -> None:
    """Wait until every request that stalls is in flight."""
    while backend.hanging < len(backend.stalled):
        await asyncio.sleep(0.005)


async def _both(provider: str, chain: list[str], urls: list[str], timeout: float) -> list[ExtractResponse]:
    """The sync call's answer and the async call's, each back soon after its deadline."""
    started = time.monotonic()
    sync = await asyncio.to_thread(_sync, provider, chain, urls, timeout)
    async with AsyncWebRouter(**_options(chain)) as arouter:
        answer = await arouter.extract(urls, provider=provider, timeout=timeout)
    assert time.monotonic() - started < 2 * timeout + MARGIN
    return [sync, answer]


def _outcome(response: ExtractResponse) -> dict[str, Any]:
    return response.model_dump(include={"provider", "documents", "failures", "raw"})


@pytest.mark.parametrize("provider", ["one-by-one", "auto", "max"])
async def test_pages_read_before_a_backend_hangs_on_the_last_url_are_kept(provider: str) -> None:
    sync, answer = await _both(provider, ["one-by-one"], URLS, timeout=0.5)

    assert [document.url for document in answer.documents] == URLS[:2]
    assert [(failure.url, failure.kind) for failure in answer.failures] == [(HANGS_ON, "timeout")]
    assert _outcome(answer) == _outcome(sync)


@pytest.mark.parametrize(("provider", "kind"), [("auto", "timeout"), ("max", "upstream")])
async def test_a_partial_answer_is_kept_when_the_next_backend_hangs(provider: str, kind: str) -> None:
    """``auto`` was retrying the failed URL when time ran out; ``max`` never retries, so the backend's reason stands."""
    sync, answer = await _both(provider, ["first", "hang"], URLS[:2], timeout=0.4)

    assert [document.url for document in answer.documents] == URLS[:1]
    assert [(failure.url, failure.kind) for failure in answer.failures] == [(URLS[1], kind)]
    assert _outcome(answer) == _outcome(sync)


async def test_a_blank_page_held_at_the_deadline_is_returned_as_the_sync_call_returns_it() -> None:
    sync, answer = await _both("auto", ["blank", "hang"], URLS[:1], timeout=0.3)

    assert [(document.url, document.content) for document in answer.documents] == [(URLS[0], "")]
    assert _outcome(answer) == _outcome(sync)


async def test_a_document_the_parser_read_is_kept_when_the_web_chain_hangs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_First, "name", "parser")
    register_extract_provider("parser", _First)
    document = "https://a.example/report.pdf"
    config = {"auto": {"chain": {"extract": ["hang"]}, "document_parser": "parser"}}
    try:
        async with AsyncWebRouter(provider_config=config) as router:
            answer = await router.extract([document, URLS[1]], timeout=0.3)
    finally:
        unregister_extract_provider("parser")

    assert [page.url for page in answer.documents] == [document]
    assert [(failure.url, failure.kind) for failure in answer.failures] == [(URLS[1], "timeout")]


@pytest.mark.parametrize("provider", ["auto", "max"])
async def test_a_call_that_read_nothing_still_raises_the_deadline(provider: str) -> None:
    with pytest.raises(DeadlineExceededError) as sync:
        await asyncio.to_thread(_sync, provider, ["hang"], URLS[:2], 0.2)
    with pytest.raises(DeadlineExceededError) as caught:
        async with AsyncWebRouter(**_options(["hang"])) as arouter:
            await arouter.extract(URLS[:2], provider=provider, timeout=0.2)

    assert str(caught.value) == str(sync.value)
    assert _Hang.cancelled == 2, "each request in flight is cut off, not left running"


async def test_max_names_a_backend_that_failed_by_itself_beside_one_that_hung() -> None:
    """Not a call that only ran out of time: the refusal is the caller's to fix, as the sync race says."""
    with pytest.raises(AllProvidersFailedError) as sync:
        await asyncio.to_thread(_sync, "max", ["refuses", "hang"], URLS[:1], 0.2)
    with pytest.raises(AllProvidersFailedError, match=r"HTTP 401.*0\.2s deadline") as caught:
        async with AsyncWebRouter(**_options(["refuses", "hang"])) as router:
            await router.extract(URLS[:1], provider="max", timeout=0.2)

    assert str(caught.value) == str(sync.value)
    assert caught.value.retryable and sync.value.retryable, "the backend that ran out of time may answer next time"


@pytest.mark.parametrize("provider", ["auto", "max"])
async def test_an_answer_that_arrives_as_the_deadline_does_loses_no_page(provider: str) -> None:
    """The last page and the deadline fall due in one turn of the loop: that page is read or timed out, never both."""
    timeout = 0.3
    async with AsyncWebRouter(**_options(["at-deadline"])) as router:
        call = asyncio.create_task(router.extract(URLS, provider=provider, timeout=timeout))
        await _AtDeadline.waiting.wait()
        time.sleep(timeout)  # the deadline passes while the loop is held, so both are due when it turns
        _AtDeadline.answer.set()
        answer = await call

    assert [document.url for document in answer.documents][:2] == URLS[:2]
    late = [document.url for document in answer.documents][2:] + [failure.url for failure in answer.failures]
    assert late == [HANGS_ON]


@pytest.mark.parametrize("provider", ["auto", "max"])
@pytest.mark.parametrize("backend", ["one-by-one", "hang"])
@pytest.mark.parametrize("times", [1, 2])
async def test_a_callers_own_cancellation_propagates(provider: str, backend: str, times: int) -> None:
    """With pages read or none, and when the caller cancels again while the first cancellation is unwinding."""
    stalled = _BY_NAME[backend]
    async with AsyncWebRouter(**_options([backend])) as router:
        before = asyncio.all_tasks()
        call = asyncio.create_task(router.extract(URLS, provider=provider, timeout=30))
        await _all_hanging(stalled)
        for _ in range(times):
            call.cancel()
            await asyncio.sleep(0)
        with pytest.raises(asyncio.CancelledError):
            await call
        await asyncio.sleep(0.05)
        assert asyncio.all_tasks() == before, "no request is left running"

    assert stalled.cancelled == len(stalled.stalled), "each request in flight is cancelled with the call"


@pytest.mark.parametrize("provider", ["auto", "max"])
async def test_a_cancellation_as_the_deadline_arrives_is_not_taken_for_the_deadline(provider: str) -> None:
    timeout = 0.3
    async with AsyncWebRouter(**_options(["one-by-one"])) as router:
        call = asyncio.create_task(router.extract(URLS, provider=provider, timeout=timeout))
        await _all_hanging(_OneByOne)
        time.sleep(timeout)  # the deadline's timer is due, and has not run, when the caller cancels
        call.cancel()
        with pytest.raises(asyncio.CancelledError):
            await call
