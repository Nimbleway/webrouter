"""A stand-in for the four backends with an index: each answers from memory and records what it was sent."""

from __future__ import annotations

from typing import Any

import pytest

from web_router import ProviderError, WebRouter
from web_router.providers.exa import ExaProvider
from web_router.providers.nimble import NimbleProvider
from web_router.providers.perplexity import PerplexityProvider
from web_router.providers.tavily import TavilyProvider
from web_router.types import SearchRequest, SearchResponse, SearchResult

BACKENDS: dict[str, type] = {
    "nimble": NimbleProvider,
    "exa": ExaProvider,
    "tavily": TavilyProvider,
    "perplexity": PerplexityProvider,
}
KEYS = ("NIMBLE_API_KEY", "EXA_API_KEY", "TAVILY_API_KEY", "PERPLEXITY_API_KEY")


class Sent:
    """What each backend was sent, in call order, and which of them fail."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.failing: set[str] = set()
        self.failing_kind: str | None = None

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def answer(self, provider: Any, request: SearchRequest) -> SearchResponse:
        self.calls.append((provider.name, provider._build_payload(request)))
        if provider.name in self.failing:
            raise ProviderError(provider.name, "down", kind=self.failing_kind)
        return SearchResponse(provider=provider.name, query=request.query, results=[SearchResult(url="https://a.com")])


@pytest.fixture(name="sent")
def sent_fixture(monkeypatch: pytest.MonkeyPatch) -> Sent:
    """The four backends with an index, keyed and answering from memory: nothing reaches the network."""
    sent = Sent()

    def _search(self: Any, request: SearchRequest) -> SearchResponse:
        return sent.answer(self, request)

    async def _asearch(self: Any, request: SearchRequest) -> SearchResponse:
        return sent.answer(self, request)

    for env_var in KEYS:
        monkeypatch.setenv(env_var, "test-key")
    for cls in BACKENDS.values():
        monkeypatch.setattr(cls, "_search", _search)
        monkeypatch.setattr(cls, "_asearch", _asearch)
    return sent


def search_with(provider: str | None = None, chain: list[str] | None = None, **options: Any) -> SearchResponse:
    config = {"auto": {"chain": chain or ["perplexity", "exa", "tavily", "nimble"]}}
    with WebRouter(provider or "auto", provider_config=config) as router:
        return router.search("ai labs", data_apis=False, **options)


def built(provider: str, **options: Any) -> dict[str, Any]:
    return BACKENDS[provider]()._build_payload(SearchRequest(query="ai labs", **options))  # type: ignore[no-any-return]
