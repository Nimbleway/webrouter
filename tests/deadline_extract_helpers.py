"""The extract fakes of ``test_deadline_auto_extract.py``: backends that hang, fail or answer blank."""

from __future__ import annotations

import asyncio
import time

from tests.conftest import FakeExtractProvider
from web_router import ProviderError
from web_router.providers._deadline import call_budget
from web_router.types import ExtractFailure, ExtractRequest, ExtractResponse

URLS = ["https://a.example/page", "https://b.example/page", "https://c.example/page"]
HANGS_ON = URLS[2]
MARGIN = 2.0
"""How long past its deadline a call may take on a busy machine; a backend that hangs takes far longer."""


class Stalls(FakeExtractProvider):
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


class OneByOne(Stalls):
    name = "one-by-one"
    stalled = (HANGS_ON,)


class Hang(Stalls):
    name = "hang"


class AtDeadline(FakeExtractProvider):
    """Holds its last URL until the test lets it answer."""

    name = "at-deadline"
    waiting: asyncio.Event
    answer: asyncio.Event

    async def _aextract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        if HANGS_ON in urls:
            self.waiting.set()
            await self.answer.wait()
        return self._respond(request, urls)


class First(FakeExtractProvider):
    """Reads the first URL and fails the rest with an ``upstream`` failure, all in one call."""

    name = "first"
    batches_urls = True

    def _respond(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        failures = [ExtractFailure(url=url, error="upstream 503", kind="upstream") for url in urls[1:]]
        return super()._respond(request, urls[:1]).model_copy(update={"failures": failures})


class Refuses(FakeExtractProvider):
    name = "refuses"

    def _respond(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        raise ProviderError(self.name, "HTTP 401", kind="auth")


class Blank(FakeExtractProvider):
    name = "blank"

    def _respond(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        answer = super()._respond(request, urls)
        blank = [document.model_copy(update={"content": ""}) for document in answer.documents]
        return answer.model_copy(update={"documents": blank})


BY_NAME: dict[str, type[Stalls]] = {"one-by-one": OneByOne, "hang": Hang}
