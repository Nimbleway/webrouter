"""ASGI middleware that authenticates every request before the application, and so any provider, sees it.

A refused request gets the Gateway's error body, ``{"error": {"code", "message", "request_id",
"details"}}``, and never reaches the wrapped app. An accepted one carries its :class:`Principal` in
``scope["state"]["principal"]``, where Starlette's ``request.state.principal`` finds it. A key
restricted to address ranges is refused with 403 unless ``scope["state"]["client_ip"]`` holds a
resolved client inside them.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Awaitable, Callable, MutableMapping
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from web_router_gateway.auth.authenticate import Authenticator, Principal
from web_router_gateway.auth.errors import AuthCode, AuthError
from web_router_gateway.auth.source import admit

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
App = Callable[[Scope, Receive, Send], Awaitable[None]]

# Unauthenticated by design: minimal status only.
OPEN_PATHS = frozenset({"/healthz", "/readyz"})
REQUEST_ID_HEADER = b"x-webrouter-request-id"
POLICY_VIOLATION = 1008  # WebSocket close code for a refused handshake
LOOKUP_WORKERS = 8
MAX_PENDING_LOOKUPS = 8 * LOOKUP_WORKERS  # beyond this, a cold lookup is refused at once, not queued
CLIENT_IP_STATE = "client_ip"  # where the client-ip middleware leaves its resolved address


class KeyAuthMiddleware:
    def __init__(self, app: App, authenticator: Authenticator, *, open_paths: frozenset[str] = OPEN_PATHS) -> None:
        self.app = app
        self.authenticator = authenticator
        self.open_paths = open_paths
        # SQL reads get their own threads, so a burst of unknown keys never queues the app's to_thread work.
        self._lookups = ThreadPoolExecutor(LOOKUP_WORKERS, thread_name_prefix="webrouter-key-lookup")
        self._pending = 0  # lookups waiting for or holding a lookup thread; only the event loop touches it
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
            principal = self.authenticator.authenticate_cached(authorization)
        return principal if principal is not None else await self._lookup(authorization)

    async def _check_version(self) -> None:
        """Callers that find the check due share one run, so they never queue up on its thread."""
        if self._check is None or self._check.done():
            self._check = asyncio.get_running_loop().run_in_executor(self._checks, self.authenticator.check_version)
        await asyncio.shield(self._check)

    async def _lookup(self, authorization: str | None) -> Principal:
        if self._pending >= MAX_PENDING_LOOKUPS:
            raise AuthError(AuthCode.NOT_READY)
        loop = asyncio.get_running_loop()
        lookup = self._lookups.submit(self.authenticator.authenticate, authorization)
        self._pending += 1
        # The slot frees when the thread is done, not when a cancelled request stops waiting for it.
        lookup.add_done_callback(lambda _: loop.call_soon_threadsafe(self._release))
        return await asyncio.wrap_future(lookup)

    def _release(self) -> None:
        self._pending -= 1


def _authorization(scope: Scope) -> str | None:
    """The one Authorization header; two of them are ambiguous, so neither is used."""
    values = [value for name, value in scope.get("headers", ()) if name.lower() == b"authorization"]
    return values[0].decode("latin-1") if len(values) == 1 else None


async def _refuse(scope: Scope, send: Send, refusal: AuthError) -> None:
    if scope["type"] == "websocket":
        await send({"type": "websocket.close", "code": POLICY_VIOLATION})
        return
    request_id = uuid.uuid4().hex
    body: dict[str, object] = {
        "error": {"code": refusal.code.value, "message": refusal.message, "request_id": request_id, "details": {}}
    }
    extra: list[tuple[bytes, bytes]] = []
    if refusal.status == 401:
        extra.append((b"www-authenticate", b'Bearer realm="webrouter-gateway"'))
    if refusal.code is AuthCode.NOT_READY:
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
