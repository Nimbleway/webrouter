"""A small client for Nimble's REST API over ``httpx``, sync and async.

It covers what the Nimble providers call -- search, extract, Extract Templates
and the Web Search Agent -- and behaves as Nimble's own Python client did for
them: the same requests, headers and default limits, the same retries with
backoff on a connection failure, a timeout, a 408, 409, 429 or 5xx, and errors
that carry the status and response. Requests never follow redirects, even
with a caller's pool, so no credential header reaches another host. A
redirect raises as an error. The providers supply the configuration.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Final

import httpx

from web_router.constants_nimble import NIMBLE_MAX_CONNECTIONS, NIMBLE_MAX_KEEPALIVE_CONNECTIONS, NIMBLE_PATH_SEARCH
from web_router.providers._nimble_base import DEFAULT_TIMEOUT, NimbleBase
from web_router.providers._nimble_endpoints import Agents, Extract
from web_router.providers._nimble_errors import (
    NimbleConnectionError,
    NimbleTimeoutError,
    retry_delay,
    should_retry,
    status_error,
)


class NimbleClient(NimbleBase[httpx.Client]):
    """The sync client."""

    def __init__(self, **settings: Any) -> None:
        super().__init__(**settings)
        self.extract: Extract[dict[str, Any]] = Extract(self.request)
        self.agents: Agents[dict[str, Any]] = Agents(self.request)

    def _new_http(self) -> httpx.Client:
        return httpx.Client(timeout=DEFAULT_TIMEOUT, limits=_LIMITS, follow_redirects=False)

    def search(self, **params: Any) -> dict[str, Any]:
        return self.request("POST", NIMBLE_PATH_SEARCH, params)

    def request(self, method: str, path: str, params: dict[str, Any]) -> dict[str, Any]:
        """Send one request, retrying what is worth retrying, and return its decoded body."""
        request = self._build(method, path, params)
        for retries_taken in range(self.max_retries + 1):
            last = retries_taken == self.max_retries
            try:
                response = self._http.send(request, follow_redirects=False)
            except httpx.TransportError as exc:
                if last:
                    raise _unanswered(request, exc) from exc
                time.sleep(retry_delay(retries_taken, None))
                continue
            if response.is_success:
                return _decoded(response)
            if last or not should_retry(response):
                raise status_error(response)
            time.sleep(retry_delay(retries_taken, response.headers))
        raise AssertionError("unreachable: the last try returns or raises")

    def close(self) -> None:
        if self._owns_http:
            self._http.close()


class AsyncNimbleClient(NimbleBase[httpx.AsyncClient]):
    """The async client, the one a caller may hand a Nimble provider as ``async_client``."""

    def __init__(self, **settings: Any) -> None:
        super().__init__(**settings)
        self.extract: Extract[Any] = Extract(self.request)
        self.agents: Agents[Any] = Agents(self.request)

    def _new_http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=DEFAULT_TIMEOUT, limits=_LIMITS, follow_redirects=False)

    async def search(self, **params: Any) -> dict[str, Any]:
        return await self.request("POST", NIMBLE_PATH_SEARCH, params)

    async def request(self, method: str, path: str, params: dict[str, Any]) -> dict[str, Any]:
        """Async counterpart of :meth:`NimbleClient.request`."""
        request = self._build(method, path, params)
        for retries_taken in range(self.max_retries + 1):
            last = retries_taken == self.max_retries
            try:
                response = await self._http.send(request, follow_redirects=False)
            except httpx.TransportError as exc:
                if last:
                    raise _unanswered(request, exc) from exc
                await asyncio.sleep(retry_delay(retries_taken, None))
                continue
            if response.is_success:
                return _decoded(response)
            if last or not should_retry(response):
                raise status_error(response)
            await asyncio.sleep(retry_delay(retries_taken, response.headers))
        raise AssertionError("unreachable: the last try returns or raises")

    async def close(self) -> None:
        if self._owns_http:
            await self._http.aclose()


_LIMITS: Final = httpx.Limits(
    max_connections=NIMBLE_MAX_CONNECTIONS, max_keepalive_connections=NIMBLE_MAX_KEEPALIVE_CONNECTIONS
)


def _unanswered(request: httpx.Request, exc: Exception) -> NimbleConnectionError:
    return NimbleTimeoutError(request) if isinstance(exc, httpx.TimeoutException) else NimbleConnectionError(request)


def _decoded(response: httpx.Response) -> dict[str, Any]:
    body: dict[str, Any] = response.json()
    return body
