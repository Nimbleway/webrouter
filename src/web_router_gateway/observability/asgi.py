"""The probe and metrics routes, as ASGI middleware that answers its own paths and passes the rest on.

Wrap a listener's app outside its key middleware: ``with_probes(KeyAuthMiddleware(app, ...), readiness)`` on
the data listener, and ``with_metrics(with_probes(admin_app, readiness), metrics)`` on the admin listener.
The probes are unauthenticated and answer one status word; ``/metrics`` takes only the scrape token, so no
Gateway key, admin keys included, ever reads it. With no inner app, any other path answers 404.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from web_router_gateway.auth.middleware import App, Receive, Scope, Send
from web_router_gateway.observability.constants import (
    HEALTH_PATH,
    JSON_CONTENT_TYPE,
    METRICS_CONTENT_TYPE,
    METRICS_PATH,
    MSG_METRICS_OFF,
    MSG_NOT_FOUND,
    MSG_UNAUTHORIZED,
    NOT_FOUND_CODE,
    READY_PATH,
    REQUEST_ID_HEADER,
    SCRAPE_REALM,
    STATUS_OK,
    UNAUTHORIZED_CODE,
)
from web_router_gateway.observability.exposition import render
from web_router_gateway.observability.metrics import Registry
from web_router_gateway.observability.readiness import Readiness
from web_router_gateway.observability.scrape import ScrapeAuth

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


def with_probes(app: App | None, readiness: Readiness) -> App:
    async def probes(scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path") if scope["type"] == "http" else None
        if path not in (HEALTH_PATH, READY_PATH):
            await _pass(app, scope, receive, send)
        elif not _readable(scope):
            await _not_allowed(send)
        elif path == HEALTH_PATH:
            await _json(scope, send, 200, {"status": STATUS_OK})
        else:
            status, word = await readiness.status()
            await _json(scope, send, status, {"status": word})

    return probes


def with_metrics(app: App | None, endpoint: MetricsEndpoint) -> App:
    async def metrics(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope.get("path") != METRICS_PATH:
            await _pass(app, scope, receive, send)
        elif not endpoint.enabled or not endpoint.scrape.configured:
            await _json(scope, send, 404, _error(NOT_FOUND_CODE, MSG_METRICS_OFF))
        elif not await endpoint.scrape.check(_authorization(scope)):
            challenge = [(b"www-authenticate", SCRAPE_REALM.encode())]
            await _json(scope, send, 401, _error(UNAUTHORIZED_CODE, MSG_UNAUTHORIZED), challenge)
        elif not _readable(scope):
            await _not_allowed(send)
        else:
            await endpoint.readiness.refresh()
            await _send(scope, send, 200, render(endpoint.registry).encode(), METRICS_CONTENT_TYPE)

    return metrics


async def _pass(app: App | None, scope: Scope, receive: Receive, send: Send) -> None:
    if app is not None:
        await app(scope, receive, send)
    elif scope["type"] == "http":
        await _json(scope, send, 404, _error(NOT_FOUND_CODE, MSG_NOT_FOUND))


def _readable(scope: Scope) -> bool:
    return scope.get("method", "GET") in READ_METHODS


def _authorization(scope: Scope) -> str | None:
    """The one Authorization header; two of them are ambiguous, so neither is used."""
    values = [value for name, value in scope.get("headers", ()) if name.lower() == b"authorization"]
    return values[0].decode("latin-1") if len(values) == 1 else None


def _error(code: str, message: str) -> dict[str, object]:
    return {"error": {"code": code, "message": message, "request_id": uuid.uuid4().hex, "details": {}}}


async def _not_allowed(send: Send) -> None:
    allow = ", ".join(READ_METHODS).encode()
    await send({"type": "http.response.start", "status": METHOD_NOT_ALLOWED, "headers": [(b"allow", allow)]})
    await send({"type": "http.response.body", "body": b""})


async def _json(scope: Scope, send: Send, status: int, body: dict[str, object], extra: Headers = ()) -> None:
    headers = list(extra)
    error = body.get("error")
    if isinstance(error, dict):
        headers.append((REQUEST_ID_HEADER.encode(), str(error["request_id"]).encode()))
    await _send(scope, send, status, json.dumps(body).encode(), JSON_CONTENT_TYPE, headers)


async def _send(scope: Scope, send: Send, status: int, payload: bytes, content_type: str, extra: Headers = ()) -> None:
    headers = [
        (b"content-type", content_type.encode()),
        (b"content-length", str(len(payload)).encode()),
        (b"cache-control", b"no-store"),
        *extra,
    ]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": b"" if scope.get("method") == "HEAD" else payload})
