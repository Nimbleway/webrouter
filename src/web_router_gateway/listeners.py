"""The two listeners' applications, built apart so the admin plane is never reachable from data ingress.

The data listener takes only ``wrk_`` keys and refuses, when it is built, any route under the admin
prefix; the admin listener takes only ``wra_`` keys and serves the admin routes alone. Each runs on
its own port (``server.data`` and ``server.admin``), which the configuration keeps apart.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import Engine
from starlette.applications import Starlette
from starlette.responses import PlainTextResponse
from starlette.routing import BaseRoute, Host, Mount
from starlette.types import ASGIApp, Receive, Scope, Send

from web_router_gateway.admin.app import ADMIN_PREFIX, build_admin_app
from web_router_gateway.auth import Authenticator, KeyAuthMiddleware, KeyCache, Plane

MAX_DEPTH = 16
MSG_TOO_DEEP = " (nested too deep to inspect)"
MSG_ADMIN_ON_DATA = "{path} serves admin routes; the data listener never serves the admin prefix " + ADMIN_PREFIX


def admin_listener(engine: Engine, cache: KeyCache, *, timezone: str = "UTC") -> KeyAuthMiddleware:
    """The admin port's application: admin routes behind ``wra_`` keys."""
    app = build_admin_app(engine, timezone=timezone)
    return KeyAuthMiddleware(app, Authenticator(Plane.ADMIN, cache))


def data_listener(cache: KeyCache, routes: Sequence[BaseRoute] = ()) -> KeyAuthMiddleware:
    """The data port's application: ``routes`` behind ``wrk_`` keys, never one under the admin prefix."""
    found = _admin_route(routes, "")
    if found is not None:
        raise ValueError(MSG_ADMIN_ON_DATA.format(path=found or "/"))
    return KeyAuthMiddleware(NoAdminPaths(Starlette(routes=list(routes))), Authenticator(Plane.DATA, cache))


class NoAdminPaths:
    """Answers 404 to any request path under the admin prefix, even for a route added after build."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and _under_admin(str(scope.get("path", ""))):
            await PlainTextResponse("Not Found", status_code=404)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _admin_route(routes: Sequence[BaseRoute], prefix: str, depth: int = 0) -> str | None:
    """The first route, at any depth of mounts and hosts, whose own path is under the admin prefix.

    The admin app's routes all are, so it is found wherever it is mounted, even behind middleware.
    A tree too deep to inspect is refused as well: an uninspected subtree is never taken as safe.
    """
    for route in routes:
        path = str(getattr(route, "path", ""))
        if _under_admin(path):
            return prefix + path
        if isinstance(route, (Mount, Host)):
            app = _unwrap(route.app)
            if depth >= MAX_DEPTH or app is None:
                return prefix + path + MSG_TOO_DEEP
            found = _admin_route(getattr(app, "routes", ()), prefix + path, depth + 1)
            if found is not None:
                return found
    return None


def _unwrap(app: object) -> object:
    """Look through middleware (``.app``) to the router or application it wraps; ``None`` if too deep."""
    for _ in range(MAX_DEPTH):
        if hasattr(app, "routes") or not hasattr(app, "app"):
            return app
        app = app.app
    return None


def _under_admin(path: str) -> bool:
    normalized = "/" + path.strip("/").lower()
    return normalized == ADMIN_PREFIX or normalized.startswith(ADMIN_PREFIX + "/")
