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

from web_router_gateway.auth.authenticate import Authenticator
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
CLIENT_IP_STATE = "client_ip"  # where the client-ip middleware leaves its resolved address
NO_STORE = (b"cache-control", b"no-store")  # an error, like any answer to a keyed call, is never cached


class KeyAuthMiddleware:
    def __init__(self, app: App, authenticator: Authenticator, *, open_paths: frozenset[str] = OPEN_PATHS) -> None:
        self.app = app
        self.authenticator = authenticator
        self.open_paths = open_paths
        # SQL reads get their own threads, so a burst of unknown keys never queues the app's to_thread work.
        self._lookups = ThreadPoolExecutor(LOOKUP_WORKERS, thread_name_prefix="webrouter-key-lookup")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket") or scope.get("path") in self.open_paths:
            await self.app(scope, receive, send)
            return
        authorization = _authorization(scope)
        try:
            # Answer on the loop when no SQL is needed; a cache miss reads SQL, which blocks, so it goes to a thread.
            principal = self.authenticator.authenticate_cached(authorization)
            if principal is None:
                loop = asyncio.get_running_loop()
                principal = await loop.run_in_executor(self._lookups, self.authenticator.authenticate, authorization)
            state = dict(scope.get("state") or {})
            # Without the client-ip layer in front there is no resolved client: a restricted key is refused.
            admit(principal, state.get(CLIENT_IP_STATE))
        except AuthError as refusal:
            await _refuse(scope, send, refusal)
            return
        state["principal"] = principal
        await self.app({**scope, "state": state}, receive, send)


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
