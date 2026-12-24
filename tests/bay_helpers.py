"""What the Bay hook tests share: a fake Bay on a mock transport, and a router with the hook passed in code."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from typing import Any

import httpx
import pytest

from tests.conftest import FakeProvider
from tests.decider_helpers import TOKEN, respond
from web_router import WebRouter
from web_router.hooks_bay import BayHook
from web_router.hooks_bay_results import checked_data
from web_router.registry import register_provider, unregister_provider
from web_router.types import SearchRequest, SearchResponse, SearchResult

URL = "https://bay.test/api/enforce/hooks/v1"
AUTO = {"auto": {"chain": ["fake"]}}
Handler = Callable[[httpx.Request], httpx.Response]


class TwoResults(FakeProvider):
    def _respond(self, request: SearchRequest) -> SearchResponse:
        results = [SearchResult(url=f"https://example.com/{i}", title=f"T{i}", content=f"page {i}") for i in (0, 1)]
        return SearchResponse(provider=self.name, query=request.query, results=results, raw={"from": "vendor"})


def bay_on(monkeypatch: pytest.MonkeyPatch, url: str = URL) -> None:
    """Set the two variables that describe Bay."""
    monkeypatch.setenv("BAY_URL", url)
    monkeypatch.setenv("BAY_API_KEY", TOKEN)


def with_fake(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Bay's variables set and the ``fake`` backend registered, for a test file's autouse fixture."""
    bay_on(monkeypatch)
    register_provider("fake", TwoResults)
    yield
    unregister_provider("fake")


def bay(query: dict[str, Any] | None = None, results: dict[str, Any] | None = None) -> Handler:
    """A Bay that answers each check with its answer, allow when none is given."""

    def handler(req: httpx.Request) -> httpx.Response:
        check = json.loads(req.content)["check"]
        return respond((query if check == "query" else results) or {"decision": "allow"})

    return handler


def denying(text: str) -> Handler:
    """A Bay that allows each query and denies each result ``text`` is in."""

    def handler(req: httpx.Request) -> httpx.Response:
        sent = json.loads(req.content).get("results")
        if sent is None:
            return respond({"decision": "allow"})
        return respond({"results": [{"id": r["id"], "decision": "deny" if text in str(r) else "allow"} for r in sent]})

    return handler


def search(query: str = "patient MRN 448120", **options: Any) -> SearchResponse:
    with WebRouter("fake", hooks=[BayHook.from_env(**options)]) as router:
        return router.search(query)


def check(data: dict[str, Any], **options: Any) -> dict[str, Any] | None:
    """Bay's results check of ``data``, straight from the hook's results module."""
    return asyncio.run(checked_data(BayHook.from_env(**options), "extract", "r1", data))
