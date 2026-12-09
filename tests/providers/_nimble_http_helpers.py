"""Shared by the Nimble client's tests: a mock Nimble that answers in turn, and sleeps that do not wait."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from web_router.providers import _nimble_http
from web_router.providers._nimble_http import AsyncNimbleClient, NimbleClient

Handler = Callable[[httpx.Request], httpx.Response]


def record_sleeps(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Every wait the clients would take, in order, without taking it."""
    slept: list[float] = []
    monkeypatch.setattr(_nimble_http.time, "sleep", slept.append)

    async def _sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(_nimble_http.asyncio, "sleep", _sleep)
    return slept


def sync_client(handler: Handler, **settings: Any) -> NimbleClient:
    return NimbleClient(api_key="k", http_client=httpx.Client(transport=httpx.MockTransport(handler)), **settings)


def async_client(handler: Handler, **settings: Any) -> AsyncNimbleClient:
    transport = httpx.MockTransport(handler)
    return AsyncNimbleClient(api_key="k", http_client=httpx.AsyncClient(transport=transport), **settings)


def search(kind: str, handler: Handler, **settings: Any) -> dict[str, Any]:
    """One search on the sync or the async client, as ``kind`` says."""
    if kind == "sync":
        return sync_client(handler, **settings).search(query="q")
    return asyncio.run(async_client(handler, **settings).search(query="q"))


def answers(*responses: httpx.Response | Exception) -> tuple[Handler, list[httpx.Request]]:
    """A handler giving each response in turn, raising the exceptions, and the requests it saw."""
    seen: list[httpx.Request] = []
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return handler, seen
