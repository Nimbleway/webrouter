"""Settings and request building shared by the sync and async Nimble clients.

Kept apart from :mod:`web_router.providers._nimble_http`, which sends the
requests built here and retries them, so each module stays small.
"""

from __future__ import annotations

from typing import Any, Final, Generic, Self, TypeVar

import httpx

from web_router.constants_nimble import (
    NIMBLE_AUTH_HEADER,
    NIMBLE_BASE_URL,
    NIMBLE_BEARER,
    NIMBLE_CLIENT_SOURCE_HEADER,
    NIMBLE_CONNECT_TIMEOUT_SECONDS,
    NIMBLE_DEFAULT_MAX_RETRIES,
    NIMBLE_DEFAULT_TIMEOUT_SECONDS,
    NIMBLE_JSON_HEADERS,
)


class _Omit:
    def __repr__(self) -> str:
        return "OMIT"


OMIT: Final = _Omit()
"""A header value that leaves the header out of the request, even one the client would send."""

DEFAULT_TIMEOUT: Final = httpx.Timeout(NIMBLE_DEFAULT_TIMEOUT_SECONDS, connect=NIMBLE_CONNECT_TIMEOUT_SECONDS)
_HTTPX_DEFAULT_TIMEOUT: Final = httpx.Timeout(5.0)
"""What ``httpx`` gives a client built with no timeout: a given pool with it set none of its own."""
_UNSET: Final = object()
_OPTIONS: Final = ("extra_headers", "extra_query", "extra_body", "timeout")
_H = TypeVar("_H", httpx.Client, httpx.AsyncClient)


class NimbleBase(Generic[_H]):
    """Settings and request building shared by the sync and async clients."""

    _http: _H

    def __init__(
        self,
        *,
        api_key: str | None = None,
        base_url: str | httpx.URL | None = None,
        timeout: Any = _UNSET,
        max_retries: int = NIMBLE_DEFAULT_MAX_RETRIES,
        default_headers: dict[str, Any] | None = None,
        client_source: str | None = None,
        http_client: _H | None = None,
    ) -> None:
        """
        Args:
            api_key: Sent as a bearer token; unset, no ``Authorization`` header is sent.
            base_url: Nimble's host; unset, its public one.
            timeout: Each request's limit: seconds, an ``httpx.Timeout``, or ``None`` for none. Unset, the
                ``http_client``'s own when it set one, else three minutes with five seconds to connect.
            max_retries: Tries after the first for a failure worth retrying.
            default_headers: Sent on every request, over the client's own; :data:`OMIT` leaves one out.
            client_source: Sent as ``X-Client-Source``, so Nimble can tell who called.
            http_client: A connection pool to send through, kept open by :meth:`close`; unset, one is built.
        """
        self.api_key = api_key
        self.base_url = httpx.URL(str(base_url or NIMBLE_BASE_URL))
        self.max_retries = max_retries
        self.client_source = client_source
        self.default_headers = dict(default_headers or {})
        self._owns_http = http_client is None
        self._http = http_client if http_client is not None else self._new_http()
        self.timeout = _default_timeout(http_client) if timeout is _UNSET else timeout

    def _new_http(self) -> _H:
        raise NotImplementedError

    def copy(self, **changes: Any) -> Self:
        """A client with ``changes`` laid over these settings, sending through the same connection pool.

        ``default_headers`` are merged over the ones set here rather than replacing them.
        """
        headers = {**self.default_headers, **(changes.pop("default_headers", None) or {})}
        settings = {
            "http_client": self._http,
            "api_key": self.api_key,
            "base_url": self.base_url,
            "timeout": self.timeout,
            "max_retries": self.max_retries,
            "client_source": self.client_source,
            **changes,
        }
        return type(self)(**settings, default_headers=headers)

    with_options = copy

    def is_closed(self) -> bool:
        """Whether the connection pool this client sends through is closed."""
        return self._http.is_closed

    def _build(self, method: str, path: str, params: dict[str, Any]) -> httpx.Request:
        """One request to ``path``: a POST's fields as its JSON body, a GET's as its query."""
        fields = {key: value for key, value in params.items() if key not in _OPTIONS}
        extra_query = params.get("extra_query") or {}
        body = {**fields, **(params.get("extra_body") or {})} if method == "POST" else None
        query = {**(fields if method == "GET" else {}), **extra_query}
        url = self.base_url.copy_with(path=self.base_url.path.rstrip("/") + path)
        headers = self._headers(params.get("extra_headers") or {})
        request = self._http.build_request(
            method,
            url,
            json=body,
            params=query or None,
            headers={name: value for name, value in headers.items() if value is not OMIT},
            timeout=params.get("timeout", self.timeout),
        )
        # HTTPX merges the pool's headers when it builds the request.
        for name, value in headers.items():
            if value is OMIT:
                request.headers.pop(name, None)
        return request

    def _headers(self, extra: dict[str, Any]) -> dict[str, Any]:
        """Merge Nimble's header layers by name in any case, retaining explicit omissions."""
        own = dict(NIMBLE_JSON_HEADERS)
        if self.api_key:
            own[NIMBLE_AUTH_HEADER] = f"{NIMBLE_BEARER}{self.api_key}"
        if self.client_source is not None:
            own[NIMBLE_CLIENT_SOURCE_HEADER] = self.client_source
        merged: dict[str, Any] = {}
        for source in (own, self.default_headers, extra):
            for name, value in source.items():
                merged = {key: kept for key, kept in merged.items() if key.lower() != name.lower()}
                merged[name] = value
        return merged


def _default_timeout(http_client: httpx.Client | httpx.AsyncClient | None) -> httpx.Timeout:
    """A given pool's own timeout when it set one, else Nimble's three minutes."""
    if http_client is not None and http_client.timeout != _HTTPX_DEFAULT_TIMEOUT:
        return http_client.timeout
    return DEFAULT_TIMEOUT
