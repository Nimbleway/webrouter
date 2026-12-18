"""The fake vendor's search, extract and answer providers, and the registry entries that plug every method in.

Each class is made per vendor and name by :func:`provider_class`; its calls go through
:meth:`~tests.fixtures.fake_provider.vendor.FakeVendor.serve`, so the ledger sees every one and a scripted step
decides how it ends. Nothing here opens a socket.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from tests.fixtures.fake_provider.ledger import Call
from tests.fixtures.fake_provider.vendor import FAKE_HOST

from web_router import registry, registry_answer
from web_router.providers.answer import AnswerProvider
from web_router.providers.base import ExtractProvider, SearchProvider
from web_router.types import (
    EXTRACT_PARAMETERS,
    NORMALIZED_PARAMETERS,
    Citation,
    ExtractedDocument,
    ExtractFormat,
    ExtractRequest,
    ExtractResponse,
    SearchRequest,
    SearchResponse,
    SearchResult,
)
from web_router.types_answer import ANSWER_PARAMETERS, AnswerRequest, AnswerResponse

if TYPE_CHECKING:
    from tests.fixtures.fake_provider.vendor import FakeVendor


def page_url(provider: str, attempt_id: str) -> str:
    """The URL a fake answer cites: unique per attempt, on a host that never resolves."""
    return f"https://{FAKE_HOST.format(provider=provider)}/r/{attempt_id}"


class Served:
    """What every fake provider shares: its vendor, and a call into it booked under this provider's name and key."""

    vendor: ClassVar[FakeVendor]
    name: ClassVar[str]
    api_key: str | None

    def _serve(self, method: str, subject: str) -> Call:
        return self.vendor.serve(self.name, method, self.api_key, subject)

    async def _aserve(self, method: str, subject: str) -> Call:
        return await self.vendor.aserve(self.name, method, self.api_key, subject)


class FakeSearch(Served, SearchProvider):
    supported_parameters = NORMALIZED_PARAMETERS

    def _answer(self, request: SearchRequest, call: Call) -> SearchResponse:
        url = page_url(self.name, call.attempt_id)
        return SearchResponse(
            provider=self.name,
            query=request.query,
            results=[SearchResult(url=url, title=f"{self.name} result", content=f"about {request.query}")],
            request_id=call.attempt_id,
            cost_usd=call.charge_usd,
            cost_source="reported",
        )

    def _search(self, request: SearchRequest) -> SearchResponse:
        return self._answer(request, self._serve("search", request.query))

    async def _asearch(self, request: SearchRequest) -> SearchResponse:
        return self._answer(request, await self._aserve("search", request.query))


class FakeExtract(Served, ExtractProvider):
    supported_parameters = EXTRACT_PARAMETERS
    supported_formats: frozenset[ExtractFormat] = frozenset({"markdown", "html", "text"})
    default_format: ExtractFormat = "markdown"

    def _answer(self, request: ExtractRequest, urls: list[str], call: Call) -> ExtractResponse:
        text = f"{self.name} page {call.attempt_id} " * 8
        docs = [
            ExtractedDocument(url=url, title=self.name, content=text, format=self.format_of(request)) for url in urls
        ]
        raw = [{"attempt_id": call.attempt_id}]
        return ExtractResponse(
            provider=self.name, documents=docs, raw=raw, cost_usd=call.charge_usd, cost_source="reported"
        )

    def _extract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        return self._answer(request, urls, self._serve("extract", " ".join(urls)))

    async def _aextract(self, request: ExtractRequest, urls: list[str]) -> ExtractResponse:
        return self._answer(request, urls, await self._aserve("extract", " ".join(urls)))


class FakeAnswer(Served, AnswerProvider):
    supported_parameters = ANSWER_PARAMETERS

    def _respond(self, request: AnswerRequest, call: Call) -> AnswerResponse:
        url = page_url(self.name, call.attempt_id)
        return AnswerResponse(
            provider=self.name,
            query=request.query,
            answer=f"{self.name} answers {request.query}",
            citations=[Citation(url=url, title=self.name)],
            request_id=call.attempt_id,
            raw=[{"attempt_id": call.attempt_id}],
            cost_usd=call.charge_usd,
            cost_source="reported",
        )

    def _answer(self, request: AnswerRequest) -> AnswerResponse:
        return self._respond(request, self._serve("answer", request.query))

    async def _aanswer(self, request: AnswerRequest) -> AnswerResponse:
        return self._respond(request, await self._aserve("answer", request.query))


def _bases() -> dict[str, type]:
    from tests.fixtures.fake_provider.jobs import FakeBrowse, FakeResearch
    from tests.fixtures.fake_provider.live_data import FakeLiveData

    return {
        "search": FakeSearch,
        "extract": FakeExtract,
        "answer": FakeAnswer,
        "live_data": FakeLiveData,
        "research": FakeResearch,
        "browse": FakeBrowse,
    }


REGISTRIES: dict[str, tuple[Any, Any]] = {
    "search": (registry.register_provider, registry.unregister_provider),
    "extract": (registry.register_extract_provider, registry.unregister_extract_provider),
    "answer": (registry_answer.register_answer_provider, registry_answer.unregister_answer_provider),
    "live_data": (registry.register_live_data_provider, registry.unregister_live_data_provider),
    "research": (registry.register_research_provider, registry.unregister_research_provider),
    "browse": (registry.register_browse_provider, registry.unregister_browse_provider),
}
"""Each method's ``(register, unregister)`` pair in the library's registry."""


def provider_class(vendor: FakeVendor, method: str, name: str) -> type:
    """A provider class for ``method`` named ``name``, served by ``vendor``."""
    base = _bases()[method]
    return type(f"{base.__name__}_{name}", (base,), {"name": name, "vendor": vendor})
