"""One call to a WebRouter Gateway: its HTTP request, sent once and never retried, and what a failed send raises.

The client goes only to the Gateway's URL: it follows no redirect and reads no proxy or netrc setting from
the environment, so the key reaches nothing else. ``SSL_CERT_FILE`` and ``SSL_CERT_DIR`` are honoured, as on a direct
call: a Gateway may have a certificate of its operator's own authority.
"""

from __future__ import annotations

from typing import NoReturn

import httpx

from web_router.client_gateway_answer import ResponseT, read_answer
from web_router.client_requests import with_timeout
from web_router.constants_gateway import (
    GATEWAY_CONNECT_TIMEOUT_S,
    GATEWAY_CONNECTION_LOST,
    GATEWAY_PATH,
    GATEWAY_RETRY_KEY_HEADER,
    GATEWAY_TIMEOUT_S,
    GATEWAY_UNREACHABLE,
    GATEWAY_URL_NAME,
    GATEWAY_VENDOR_FIELD,
    MSG_GATEWAY_CONNECTION_LOST,
    MSG_GATEWAY_KEY,
    MSG_GATEWAY_MAY_BILL,
    MSG_GATEWAY_MAY_HAVE_BILLED,
    MSG_GATEWAY_NO_URL,
    MSG_GATEWAY_RETRY_KEY,
    MSG_GATEWAY_UNREACHABLE,
    RETRY_KEY,
)
from web_router.exceptions import ConfigurationError, DeadlineExceededError
from web_router.exceptions_gateway import GatewayError
from web_router.exceptions_typed import InvalidParameterError
from web_router.providers._user_agent import with_user_agent
from web_router.routing.remote_config import request_headers, visible_ascii
from web_router.routing.remote_url import checked_url
from web_router.types import NormalizedRequest

NOTHING_SENT = (httpx.ConnectError, httpx.ConnectTimeout)
"""The failures to reach the Gateway, which come before the request is sent."""


class _Transport:
    """What the sync and async transports share: the checked address and key, and the request a call becomes."""

    def __init__(self, url: str, api_key: str) -> None:
        """
        Raises:
            ConfigurationError: for a key that cannot ride in a header, or a URL that is not ``https``, or ``http``
                to this machine; neither is echoed.
        """
        if not isinstance(url, str) or not url.strip():
            raise ConfigurationError(MSG_GATEWAY_NO_URL)
        key = api_key.strip() if isinstance(api_key, str) else ""  # as a direct router reads a vendor's key
        if not key or not visible_ascii(key):
            raise ConfigurationError(MSG_GATEWAY_KEY)
        self._url = checked_url(url, httpx, name=GATEWAY_URL_NAME).rstrip("/")
        self._headers = with_user_agent(request_headers(key))

    def _request(
        self, method: str, request: NormalizedRequest, provider: str, timeout: float | None, retry_key: str | None
    ) -> httpx.Request:
        """The POST for ``request``, holding only what the caller set: the Gateway refuses some fields by name."""
        # Not left to the Gateway: a proxy may drop an empty header, and the call would then run under no key.
        if retry_key is not None and not (retry_key and visible_ascii(retry_key)):
            raise InvalidParameterError(RETRY_KEY, MSG_GATEWAY_RETRY_KEY)
        limit = with_timeout(None, timeout)  # refuses a timeout that is no number of seconds
        seconds = GATEWAY_TIMEOUT_S if limit is None or limit.time_limit_s is None else limit.time_limit_s
        if seconds <= 0:  # to httpx a zero is not "no time left"
            raise DeadlineExceededError(provider, seconds)
        return httpx.Request(
            "POST",
            self._url + GATEWAY_PATH.format(method=method),
            json={**request.model_dump(mode="json", exclude_defaults=True), GATEWAY_VENDOR_FIELD: provider},
            headers=self._headers if retry_key is None else {**self._headers, GATEWAY_RETRY_KEY_HEADER: retry_key},
            extensions={
                "timeout": httpx.Timeout(seconds, connect=min(seconds, GATEWAY_CONNECT_TIMEOUT_S)).as_dict(),
            },
        )


def _raise_failed(failed: httpx.HTTPError, provider: str, timeout: float | None) -> NoReturn:
    """Raise what a send that brought no answer amounts to, without httpx's error, which holds the request."""
    kind = type(failed).__name__
    if isinstance(failed, NOTHING_SENT):
        raise GatewayError(GATEWAY_UNREACHABLE, MSG_GATEWAY_UNREACHABLE.format(kind=kind), retryable=True)
    if isinstance(failed, httpx.TimeoutException):
        late = DeadlineExceededError(provider, GATEWAY_TIMEOUT_S if timeout is None else timeout)
        if not isinstance(failed, httpx.PoolTimeout):  # that one waited for a free connection, and sent nothing
            late.args = (str(late) + MSG_GATEWAY_MAY_BILL,)
        raise late
    message = MSG_GATEWAY_CONNECTION_LOST.format(kind=kind) + MSG_GATEWAY_MAY_HAVE_BILLED
    raise GatewayError(GATEWAY_CONNECTION_LOST, message)


class GatewayTransport(_Transport):
    """Calls a Gateway over a pool of connections, until :meth:`close`."""

    def __init__(self, url: str, api_key: str) -> None:
        super().__init__(url, api_key)
        self._client = httpx.Client(verify=httpx.create_ssl_context(), follow_redirects=False, trust_env=False)

    def call(
        self,
        method: str,
        request: NormalizedRequest,
        model: type[ResponseT],
        provider: str,
        timeout: float | None,
        retry_key: str | None = None,
    ) -> ResponseT:
        """``method`` run by the Gateway on ``provider``; ``timeout`` limits each wait for it, not their sum.

        While the Gateway remembers ``retry_key``, a call it may have sent to a vendor is not sent again.

        Raises:
            GatewayError: when the Gateway refused the call, or no readable answer came back.
            ProviderError: when every vendor the Gateway tried failed.
            DeadlineExceededError: when a wait ran out; the Gateway may still finish the call and bill it.
        """
        sent = self._request(method, request, provider, timeout, retry_key)
        try:
            reply = self._client.send(sent)
        except httpx.HTTPError as exc:
            failed = exc
        else:
            return read_answer(model, provider, reply.status_code, reply.headers, reply.content)
        _raise_failed(failed, provider, timeout)

    def close(self) -> None:
        self._client.close()


class AsyncGatewayTransport(_Transport):
    """The async :class:`GatewayTransport`, for the one event loop that first uses it."""

    def __init__(self, url: str, api_key: str) -> None:
        super().__init__(url, api_key)
        self._client = httpx.AsyncClient(verify=httpx.create_ssl_context(), follow_redirects=False, trust_env=False)

    async def call(
        self,
        method: str,
        request: NormalizedRequest,
        model: type[ResponseT],
        provider: str,
        timeout: float | None,
        retry_key: str | None = None,
    ) -> ResponseT:
        """As :meth:`GatewayTransport.call`."""
        sent = self._request(method, request, provider, timeout, retry_key)
        try:
            reply = await self._client.send(sent)
        except httpx.HTTPError as exc:
            failed = exc
        else:
            return read_answer(model, provider, reply.status_code, reply.headers, reply.content)
        _raise_failed(failed, provider, timeout)

    async def aclose(self) -> None:
        await self._client.aclose()
