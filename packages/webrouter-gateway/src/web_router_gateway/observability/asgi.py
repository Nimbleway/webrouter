"""The probe and metrics routes, as ASGI middleware that answers its own paths and passes the rest on.

Wrap a listener's app outside its key middleware: ``with_probes(KeyAuthMiddleware(app, ...), readiness)`` on
the data listener, and ``with_metrics(with_probes(admin_app, readiness), endpoint)`` on the admin listener.
The probes are unauthenticated and answer one status word; ``/metrics`` takes only the scrape token, so no
Gateway key, admin keys included, ever reads it.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from web_router_gateway.auth.middleware import App, Message, Receive, Scope, Send, _authorization, send_json
from web_router_gateway.errors import error_body
from web_router_gateway.observability.constants import (
    HEALTH_PATH,
    JSON_CONTENT_TYPE,
    METRICS_CONTENT_TYPE,
    METRICS_PATH,
    MSG_METRICS_OFF,
    MSG_TOKEN_READING,
    MSG_UNAUTHORIZED,
    NOT_FOUND_CODE,
    NOT_READY_CODE,
    READY_PATH,
    SCRAPE_REALM,
    STATUS_OK,
    UNAUTHORIZED_CODE,
)
from web_router_gateway.observability.exposition import render
from web_router_gateway.observability.metrics import Registry
from web_router_gateway.observability.readiness import Readiness
from web_router_gateway.observability.scrape import ScrapeAuth
from web_router_gateway.requests.status import NO_STORE

Headers = Sequence[tuple[bytes, bytes]]
READ_METHODS = ("GET", "HEAD")
METHOD_NOT_ALLOWED = 405


@dataclass
class MetricsEndpoint:
    """What ``/metrics`` serves. ``enabled`` is ``telemetry.prometheus``; with no token, nothing is served."""

    registry: Registry
    readiness: Readiness
    scrape: ScrapeAuth
    enabled: bool = True


def with_probes(app: App, readiness: Readiness) -> App:
    async def probes(scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path") if scope["type"] == "http" else None
        if path not in (HEALTH_PATH, READY_PATH):
            await app(scope, receive, send)
        elif scope.get("method", "GET") not in READ_METHODS:
            await _not_allowed(send)
        elif path == HEALTH_PATH:
            await _word(scope, send, 200, STATUS_OK)
        else:
            status, word = await readiness.status()
            await _word(scope, send, status, word)

    return probes


def with_metrics(app: App, endpoint: MetricsEndpoint) -> App:
    async def metrics(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") != METRICS_PATH:
            await app(scope, receive, send)
        elif not endpoint.enabled or not endpoint.scrape.configured:
            await _refuse(scope, send, 404, NOT_FOUND_CODE, MSG_METRICS_OFF)
        else:
            await _scrape(scope, send, endpoint)

    return metrics


async def _scrape(scope: Scope, send: Send, endpoint: MetricsEndpoint) -> None:
    allowed = await endpoint.scrape.check(_authorization(scope))
    if allowed is None:
        await _refuse(scope, send, 503, NOT_READY_CODE, MSG_TOKEN_READING, [(b"retry-after", b"1")])
    elif not allowed:
        challenge = [(b"www-authenticate", SCRAPE_REALM.encode())]
        await _refuse(scope, send, 401, UNAUTHORIZED_CODE, MSG_UNAUTHORIZED, challenge)
    elif scope.get("method", "GET") not in READ_METHODS:
        await _not_allowed(send)
    else:
        await endpoint.readiness.refresh()
        await _send(scope, send, 200, render(endpoint.registry).encode(), METRICS_CONTENT_TYPE)


async def _refuse(scope: Scope, send: Send, status: int, code: str, message: str, extra: Headers = ()) -> None:
    request_id = uuid.uuid4().hex
    await send_json(
        _headless(scope, send), status, error_body(code, message, request_id), request_id, [NO_STORE, *extra]
    )


async def _not_allowed(send: Send) -> None:
    allow = ", ".join(READ_METHODS).encode()
    await send({"type": "http.response.start", "status": METHOD_NOT_ALLOWED, "headers": [(b"allow", allow)]})
    await send({"type": "http.response.body", "body": b""})


async def _word(scope: Scope, send: Send, status: int, word: str) -> None:
    await _send(scope, send, status, json.dumps({"status": word}).encode(), JSON_CONTENT_TYPE)


def _headless(scope: Scope, send: Send) -> Send:
    """``send``, but a HEAD reply keeps its headers and drops its body."""
    if scope.get("method") != "HEAD":
        return send

    async def head(message: Message) -> None:
        await send({**message, "body": b""} if message["type"] == "http.response.body" else message)

    return head


async def _send(scope: Scope, send: Send, status: int, payload: bytes, content_type: str) -> None:
    headers = [(b"content-type", content_type.encode()), (b"content-length", str(len(payload)).encode()), NO_STORE]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await _headless(scope, send)({"type": "http.response.body", "body": payload})
