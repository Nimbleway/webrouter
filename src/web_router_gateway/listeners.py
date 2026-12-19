"""The two listeners' applications, built apart so the admin plane is never reachable from data ingress.

The data listener takes only ``wrk_`` keys and refuses, when it is built, any route under the admin
prefix; the admin listener takes only ``wra_`` keys and serves the admin routes alone. Each runs on
its own port (``server.data`` and ``server.admin``), which the configuration keeps apart.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import Engine
from starlette.applications import Starlette
from starlette.routing import BaseRoute, Mount, Route

from web_router_gateway.admin.app import ADMIN_PREFIX, build_admin_app, is_admin_app
from web_router_gateway.auth import Authenticator, KeyAuthMiddleware, KeyCache, Plane

MSG_ADMIN_ON_DATA = "{path} serves admin routes; the data listener never serves the admin prefix " + ADMIN_PREFIX


def admin_listener(engine: Engine, cache: KeyCache, *, timezone: str = "UTC") -> KeyAuthMiddleware:
    """The admin port's application: admin routes behind ``wra_`` keys."""
    app = build_admin_app(engine, timezone=timezone)
    return KeyAuthMiddleware(app, Authenticator(Plane.ADMIN, cache))


def data_listener(cache: KeyCache, routes: Sequence[BaseRoute] = ()) -> KeyAuthMiddleware:
    """The data port's application: ``routes`` behind ``wrk_`` keys, never one under the admin prefix."""
    for route in routes:
        path = route.path if isinstance(route, (Route, Mount)) else ""
        if _under_admin(path) or (isinstance(route, Mount) and is_admin_app(route.app)):
            raise ValueError(MSG_ADMIN_ON_DATA.format(path=path or "/"))
    return KeyAuthMiddleware(Starlette(routes=list(routes)), Authenticator(Plane.DATA, cache))


def _under_admin(path: str) -> bool:
    normalized = "/" + path.strip("/").lower()
    return normalized == ADMIN_PREFIX or normalized.startswith(ADMIN_PREFIX + "/")
