"""ASGI middleware that authenticates every request before the application, and so any provider, sees it.

A refused request gets the Gateway's error body, ``{"error": {"code", "message", "request_id",
"details"}}``, and never reaches the wrapped app. An accepted one carries its :class:`Principal` in
``scope["state"]["principal"]``, where Starlette's ``request.state.principal`` finds it. A key
restricted to address ranges is refused with 403 unless ``scope["state"]["client_ip"]`` holds a
resolved client inside them.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
import uuid
from collections.abc import Awaitable, Callable, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from web_router_gateway.auth.authenticate import Authenticator, Principal
from web_router_gateway.auth.cache import VERSION_CHECK_SECONDS
from web_router_gateway.auth.errors import AuthCode, AuthError
from web_router_gateway.auth.source import admit
from web_router_gateway.errors import REQUEST_ID_HEADER, error_body

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
App = Callable[[Scope, Receive, Send], Awaitable[None]]

# Unauthenticated by design: minimal status only.
OPEN_PATHS = frozenset({"/healthz", "/readyz"})
POLICY_VIOLATION = 1008  # WebSocket close code for a refused handshake
LOOKUP_WORKERS = 8
MAX_PENDING_LOOKUPS = 8 * LOOKUP_WORKERS  # running or waiting; beyond this, a new lookup is refused, not queued
CLIENT_IP_STATE = "client_ip"  # where the client-ip middleware leaves its resolved address
NO_STORE = (b"cache-control", b"no-store")  # an error, like any answer to a keyed call, is never cached


class KeyAuthMiddleware:
    """Serves one event loop: the shared version check and lookups belong to the loop that started them."""

    def __init__(self, app: App, authenticator: Authenticator, *, open_paths: frozenset[str] = OPEN_PATHS) -> None:
        self.app = app
        self.authenticator = authenticator
        self.open_paths = open_paths
        # SQL reads get their own threads, so a burst of unknown keys never queues the app's to_thread work.
        self._lookups = ThreadPoolExecutor(LOOKUP_WORKERS, thread_name_prefix="webrouter-key-lookup")
        self._slots = threading.BoundedSemaphore(MAX_PENDING_LOOKUPS)  # freed by the lookup thread when done
        self._inflight: dict[str | None, asyncio.Future[Principal]] = {}  # one lookup per key, however many callers
        # The version check has a thread of its own, so a cached caller never waits behind cold lookups.
        self._checks = ThreadPoolExecutor(1, thread_name_prefix="webrouter-key-version")
        self._check: asyncio.Future[None] | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or scope.get("path") in self.open_paths:
            await self.app(scope, receive, send)
            return
        authorization = _authorization(scope)
        try:
            principal = await self._principal(authorization)
            state = dict(scope.get("state") or {})
            # Without the client-ip layer in front there is no resolved client: a restricted key is refused.
            admit(principal, state.get(CLIENT_IP_STATE))
        except AuthError as refusal:
            await _refuse(scope, send, refusal)
            return
        state["principal"] = principal
        await self.app({**scope, "state": state}, receive, send)

    async def _principal(self, authorization: str | None) -> Principal:
        # Answer on the loop when no SQL is needed; a cache miss reads SQL, which blocks, so it goes to a thread.
        principal = self.authenticator.authenticate_cached(authorization)
        if principal is None and self.authenticator.version_due():
            await self._check_version()
            principal = self.authenticator.authenticate_cached(authorization, checked=True)
        return principal if principal is not None else await self._lookup(authorization)

    async def _check_version(self) -> None:
        """Callers that find the check due share one run, and wait for it a second at most.

        A check still running after that is treated like a failed one: cached entries expire on schedule.
        """
        if self._check is None or self._check.done():
            self._check = asyncio.get_running_loop().run_in_executor(self._checks, self.authenticator.check_version)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(asyncio.shield(self._check), VERSION_CHECK_SECONDS)

    async def _lookup(self, authorization: str | None) -> Principal:
        shared = self._inflight.get(authorization)
        if shared is None:
            if not self._slots.acquire(blocking=False):
                raise AuthError(AuthCode.NOT_READY)
            lookup = self._lookups.submit(self.authenticator.authenticate, authorization)
            lookup.add_done_callback(lambda _: self._slots.release())
            shared = self._inflight[authorization] = asyncio.wrap_future(lookup)
            shared.add_done_callback(lambda _: self._inflight.pop(authorization, None))
        # A caller that stops waiting leaves the lookup, and its slot, to the others and to its thread.
        return await asyncio.shield(shared)


def _authorization(scope: Scope) -> str | None:
    """The one Authorization header; two of them are ambiguous, so neither is used."""
    values = [value for name, value in scope.get("headers", ()) if name.lower() == b"authorization"]
    return values[0].decode("latin-1") if len(values) == 1 else None


async def _refuse(scope: Scope, send: Send, refusal: AuthError) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": POLICY_VIOLATION})
        return
    request_id = uuid.uuid4().hex
    retryable = refusal.code is AuthCode.NOT_READY
    body = error_body(refusal.code.value, refusal.message, request_id, {"retryable": True} if retryable else None)
    extra = [NO_STORE]
    if refusal.status == 401:
        extra.append((b"www-authenticate", b'Bearer realm="webrouter-gateway"'))
    if retryable:
        extra.append((b"retry-after", b"1"))
    await send_json(send, refusal.status, body, request_id, extra)


async def send_json(
    send: Send, status: int, body: dict[str, object], request_id: str, extra: list[tuple[bytes, bytes]] | None = None
) -> None:
    """Send one JSON response carrying its request ID in the Gateway's request-ID header."""
    payload = json.dumps(body).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(payload)).encode()),
        (REQUEST_ID_HEADER, request_id.encode()),
        *(extra or []),
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": payload})
