"""The data listener's ASGI app: key authentication, request status, the REST routes and ``/mcp``.

:func:`build_data_app` wires one :class:`Executor` under the transport's backend rule (never a backend that fetches
from the Gateway's own host) and returns the app a server runs.
"""

from __future__ import annotations

import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import Engine
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import BaseRoute, Route

from web_router import AsyncWebRouter
from web_router.routing import PriceSnapshot
from web_router_gateway.api import constants as c
from web_router_gateway.api.backends import serving
from web_router_gateway.api.live_data import discovery_routes
from web_router_gateway.api.me import me_route
from web_router_gateway.api.openapi import openapi_document
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.api.routes import error_response, operation_routes
from web_router_gateway.auth import Authenticator, KeyCache, Plane
from web_router_gateway.auth.middleware import OPEN_PATHS, App
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.execution import Executor, Grants, Prices, grant_for
from web_router_gateway.limits import Limiter
from web_router_gateway.middleware.asgi import guard
from web_router_gateway.providers import RouterPool
from web_router_gateway.requests import ClaimStore, RequestStatusApp

if TYPE_CHECKING:  # the browser package needs this one's error registry
    from web_router_gateway.browser import Browsers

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
    browsers: Browsers | None = None,
) -> App:
    """The data listener's app: each client resolved, then authenticated, then status reads and REST routes."""
    from web_router_gateway.api.browser import browser_routes
    from web_router_gateway.api.constants_browser import VIEWER_FILES
    from web_router_gateway.api.live_view import live_view_route
    from web_router_gateway.api.viewer_page import viewer_routes
    from web_router_gateway.mcp import MCP_PATH, GatewayTools, McpApp

    base = grants or (lambda principal: grant_for(config, principal))
    served = serving(base)
    executor = Executor(config, pool, engine, claims, prices=prices, grants=served)
    document = openapi_document()

    async def openapi(_: Request) -> Response:
        return JSONResponse(document)

    limiter = Limiter.from_config(config)
    routes: list[BaseRoute] = [Route(c.OPENAPI_PATH, openapi)]
    routes += operation_routes(executor, served, config.policy.default, limiter)
    routes += discovery_routes(executor, served, limiter)
    tools = GatewayTools(executor, served, config.policy.default, limiter, browsers)
    routes.append(Route(MCP_PATH, McpApp(tools)))
    routes.append(me_route(engine, served, limiter, config))
    routes += browser_routes(browsers, served, limiter)
    open_paths = OPEN_PATHS
    if browsers is not None and config.browser.takeover_keys:
        routes += [live_view_route(browsers), *viewer_routes()]
        open_paths |= VIEWER_FILES.keys()
    handlers: dict[Any, Any] = {HTTP_NOT_FOUND: _http_error, HTTP_METHOD_NOT_ALLOWED: _http_error}
    app = Starlette(routes=routes, exception_handlers=handlers)
    checked = RequestStatusApp(claims, app)
    return guard(checked, Authenticator(Plane.DATA, cache), config.server.client_ip, open_paths=open_paths)


async def _http_error(_: Request, error: Exception) -> Response:
    """Starlette's own 404 and 405, in the Gateway's error body; a route's other HTTP errors keep their own."""
    status = getattr(error, "status_code", HTTP_NOT_FOUND)
    if status == HTTP_METHOD_NOT_ALLOWED:
        refusal = ApiError(ApiCode.HTTP_METHOD_NOT_SUPPORTED, c.MSG_HTTP_METHOD)
    else:
        refusal = ApiError(ApiCode.ROUTE_NOT_FOUND, c.MSG_ROUTE_NOT_FOUND)
    return error_response(refusal, uuid.uuid4().hex)
