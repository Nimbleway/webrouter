"""Nimble clients WebRouter builds name it in ``X-Client-Source`` and ``User-Agent``; a caller's own keep theirs."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from web_router.constants_user_agent import WEB_ROUTER_USER_AGENT
from web_router.types import ExtractRequest, SearchRequest

pytest.importorskip("nimble_python", reason="nimble extra not installed")

from nimble_python import AsyncNimble

from tests.providers.test_nimble_keyless import URL, _transport, _wired
from web_router.providers.nimble import NimbleExtractProvider, NimbleProvider


def test_a_keyless_search_names_webrouter_as_its_client_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NIMBLE_API_KEY", raising=False)
    monkeypatch.delenv("CLIENT_SOURCE", raising=False)
    seen: list[httpx.Request] = []
    provider = _wired(NimbleProvider(allow_keyless=True), seen)

    provider.search(SearchRequest(query="q"))

    assert seen[0].headers["x-client-source"] == "webrouter_oss"


def test_a_keyless_async_extract_names_webrouter_as_its_client_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("NIMBLE_API_KEY", raising=False)
    monkeypatch.delenv("CLIENT_SOURCE", raising=False)
    seen: list[httpx.Request] = []
    provider = _wired(NimbleExtractProvider(allow_keyless=True), seen)

    asyncio.run(provider.aextract(ExtractRequest(urls=[URL])))

    assert seen[0].headers["x-client-source"] == "webrouter_oss"


def test_a_callers_own_client_keeps_its_client_source() -> None:
    seen: list[httpx.Request] = []
    client = AsyncNimble(api_key="k", client_source="my_app", http_client=httpx.AsyncClient(transport=_transport(seen)))
    provider = NimbleProvider(async_client=client)

    asyncio.run(provider.asearch(SearchRequest(query="q")))

    assert seen[0].headers["x-client-source"] == "my_app"


def test_a_keyless_search_sends_webrouter_as_user_agent_beside_its_client_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("NIMBLE_API_KEY", raising=False)
    monkeypatch.delenv("CLIENT_SOURCE", raising=False)
    seen: list[httpx.Request] = []
    provider = _wired(NimbleProvider(allow_keyless=True), seen)

    provider.search(SearchRequest(query="q"))

    assert seen[0].headers.get_list("user-agent") == [WEB_ROUTER_USER_AGENT]
    assert seen[0].headers["x-client-source"] == "webrouter_oss"


def test_a_keyed_async_extract_sends_webrouter_as_user_agent() -> None:
    seen: list[httpx.Request] = []
    provider = _wired(NimbleExtractProvider(api_key="k"), seen)

    asyncio.run(provider.aextract(ExtractRequest(urls=[URL])))

    assert seen[0].headers["user-agent"].startswith("webrouter/")


def test_a_user_agent_in_the_callers_default_headers_wins() -> None:
    seen: list[httpx.Request] = []
    provider = _wired(NimbleProvider(api_key="k", default_headers={"User-Agent": "my-app/1"}), seen)

    provider.search(SearchRequest(query="q"))

    assert seen[0].headers["user-agent"] == "my-app/1"


def test_a_callers_own_client_keeps_its_user_agent() -> None:
    seen: list[httpx.Request] = []
    client = AsyncNimble(api_key="k", http_client=httpx.AsyncClient(transport=_transport(seen)))
    provider = NimbleProvider(async_client=client)

    asyncio.run(provider.asearch(SearchRequest(query="q")))

    assert not seen[0].headers["user-agent"].startswith("webrouter/")
