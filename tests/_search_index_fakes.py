"""The four backends with an index, over a stub transport that answers each request and records what was sent."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from web_router import WebRouter
from web_router.providers.exa import ExaProvider
from web_router.providers.nimble import NimbleProvider
from web_router.providers.perplexity import PerplexityProvider
from web_router.providers.tavily import TavilyProvider
from web_router.types import SearchRequest, SearchResponse
from web_router.types_errors import ERROR_KIND_TARGET

BACKENDS: dict[str, type] = {
    "nimble": NimbleProvider,
    "exa": ExaProvider,
    "tavily": TavilyProvider,
    "perplexity": PerplexityProvider,
}
HOSTS = {
    "sdk.nimbleway.com": "nimble",
    "api.exa.ai": "exa",
    "api.tavily.com": "tavily",
    "api.perplexity.ai": "perplexity",
}
KEYS = ("NIMBLE_API_KEY", "EXA_API_KEY", "TAVILY_API_KEY", "PERPLEXITY_API_KEY")
# Nimble's SDK retries a 5xx unless told not to, which would send the failing request again.
_UPSTREAM_FAILURE = httpx.Response(503, headers={"x-should-retry": "false"}, json={"error": "down"})
_TARGET_FAILURE = httpx.Response(400, json={"error": "invalid url"})


class Sent:
    """What each backend was sent, in call order, which of them fail or answer with nothing, and how they fail."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.failing: set[str] = set()
        self.failing_kind: str | None = None
        self.empty: set[str] = set()

    @property
    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def answer(self, request: httpx.Request) -> httpx.Response:
        name = HOSTS[request.url.host]
        self.calls.append((name, json.loads(request.content)))
        if name in self.failing:
            failure = _TARGET_FAILURE if self.failing_kind == ERROR_KIND_TARGET else _UPSTREAM_FAILURE
            return httpx.Response(failure.status_code, headers=failure.headers, content=failure.content)
        results = [] if name in self.empty else [{"url": "https://a.com", "title": "A"}]
        return httpx.Response(200, json={"results": results})


@pytest.fixture(name="sent")
def sent_fixture(monkeypatch: pytest.MonkeyPatch) -> Sent:
    """The four backends with an index, keyed, every ``httpx`` client they build on a stub transport."""
    sent = Sent()
    stub = httpx.MockTransport(sent.answer)

    def _transport(self: Any, *args: Any, **kwargs: Any) -> httpx.MockTransport:
        return stub

    for env_var in KEYS:
        monkeypatch.setenv(env_var, "test-key")
    for client in (httpx.Client, httpx.AsyncClient):
        monkeypatch.setattr(client, "_init_transport", _transport)
        monkeypatch.setattr(client, "_init_proxy_transport", _transport)
    return sent


def search_with(provider: str | None = None, chain: list[str] | None = None, **options: Any) -> SearchResponse:
    config = {"auto": {"chain": chain or ["perplexity", "exa", "tavily", "nimble"]}}
    with WebRouter(provider or "auto", provider_config=config) as router:
        return router.search("ai labs", data_apis=False, **options)


def built(provider: str, **options: Any) -> dict[str, Any]:
    return BACKENDS[provider]()._build_payload(SearchRequest(query="ai labs", **options))  # type: ignore[no-any-return]
