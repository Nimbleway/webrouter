"""The data listener's ASGI app: key authentication, request status, the REST routes and a mount point for more.

:func:`build_data_app` wires one :class:`Executor` under the transport's backend rules (held backends only unless
``keyless`` is on, never a local fetch) and returns the app a server runs. ``extra_routes`` is where another module
adds its own routes, such as probes or metrics, without editing this one; the key middleware still decides which
paths are open.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Engine
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import BaseRoute, Route

from web_router import AsyncWebRouter
from web_router.routing import PriceSnapshot
from web_router_gateway.api import constants as c
from web_router_gateway.api.backends import Held, serving
from web_router_gateway.api.openapi import openapi_document
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.api.routes import error_response, operation_routes
from web_router_gateway.auth import Authenticator, KeyAuthMiddleware, KeyCache, Plane
from web_router_gateway.auth.middleware import App
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.execution import Executor, Grants, Prices, grant_for
from web_router_gateway.providers import RouterPool
from web_router_gateway.requests import ClaimStore, RequestStatusApp

HTTP_NOT_FOUND, HTTP_METHOD_NOT_ALLOWED = 404, 405


def build_data_app(
    config: GatewayConfig,
    pool: RouterPool[AsyncWebRouter, Any],
    engine: Engine,
    claims: ClaimStore,
    cache: KeyCache,
    *,
    prices: Prices = PriceSnapshot,
    grants: Grants | None = None,
    held: Held | None = None,
    extra_routes: Sequence[BaseRoute] = (),
) -> App:
    """The data listener's app: every request authenticated, then status reads, the REST routes and ``extra_routes``."""
    base = grants or (lambda principal: grant_for(config, principal))
    served = serving(base, config, held)
    executor = Executor(config, pool, engine, claims, prices=prices, grants=served)
    document = openapi_document()

    async def openapi(_: Request) -> Response:
        return JSONResponse(document)

    routes = [*operation_routes(executor, served, config.policy.default), Route(c.OPENAPI_PATH, openapi), *extra_routes]
    handlers: dict[Any, Any] = {HTTP_NOT_FOUND: _http_error, HTTP_METHOD_NOT_ALLOWED: _http_error}
    app = Starlette(routes=routes, exception_handlers=handlers)
    return KeyAuthMiddleware(RequestStatusApp(claims, app), Authenticator(Plane.DATA, cache))


async def _http_error(_: Request, error: Exception) -> Response:
    """Starlette's own 404 and 405, in the Gateway's error body; a route's other HTTP errors keep their own."""
    status = getattr(error, "status_code", HTTP_NOT_FOUND)
    if status == HTTP_METHOD_NOT_ALLOWED:
        refusal = ApiError(ApiCode.HTTP_METHOD_NOT_SUPPORTED, c.MSG_HTTP_METHOD)
    else:
        refusal = ApiError(ApiCode.ROUTE_NOT_FOUND, c.MSG_ROUTE_NOT_FOUND)
    return error_response(refusal, uuid.uuid4().hex)
