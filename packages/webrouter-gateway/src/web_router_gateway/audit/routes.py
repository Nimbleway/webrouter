"""The audit log over REST: record a route's change under the admin key that called it, and read the log."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from web_router_gateway.admin.bodies import only
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.audit.log import FILTERS, read_log
from web_router_gateway.audit.recorder import Actor, perform

MSG_REPEATED = "give each filter once"


async def perform_for(
    request: Request, engine: Engine, action: str, operation: Callable[..., Any], *values: Any, **options: Any
) -> Any:
    """:func:`.recorder.perform` in a thread, as the admin key that sent ``request``."""
    caller = request.state.principal
    actor = Actor("admin", caller.kid, caller.actor)
    return await run_in_threadpool(perform, engine, actor, action, operation, *values, **options)


def audit_route(path: str, engine: Engine) -> Route:
    async def read(request: Request) -> JSONResponse:
        given = request.query_params
        if len(given.multi_items()) > len(given):
            raise AdminError(AdminCode.INVALID_REQUEST, MSG_REPEATED)
        filters = only(dict(given), frozenset(FILTERS))
        return JSONResponse({"items": await run_in_threadpool(read_log, engine, filters)})

    return Route(path, read, methods=["GET"])
