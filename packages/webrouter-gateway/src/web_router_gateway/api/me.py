"""``GET /v1/me``: the calling key's own identity, what it may call, and its budgets this period.

The route reads only the key the caller authenticated with, found by its key id, so no request can name another key
or team. It shows no credential set and no vendor credential, and no team's spend. Budgets are the admin's own
usage view of the key (:func:`~web_router_gateway.admin.views.budget_view`), read in ``budgets.timezone``.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from web_router.constants import DELEGATING_PROVIDERS
from web_router_gateway.admin.budgets import read_usage
from web_router_gateway.admin.keys import key_by_kid
from web_router_gateway.admin.views import budget_view, usd
from web_router_gateway.api import constants as c
from web_router_gateway.api.backends import ServedGrant
from web_router_gateway.api.routes import METHODS, NO_STORE_HEADERS, REQUEST_ID, _principal, error_response, stopped
from web_router_gateway.auth import AuthCode, AuthError, Principal
from web_router_gateway.execution.grants import backend
from web_router_gateway.limits import Limiter

ME_PATH = "/v1/me"


def me_route(
    engine: Engine, grants: Callable[[Principal], ServedGrant], limiter: Limiter, *, unpriced: str, timezone: str
) -> Route:
    """The ``GET`` route; ``grants`` must be the executor's own, so it shows what a call would be allowed, and a
    grant a call would fail to read (a team without credentials) fails this read the same way."""

    async def me(request: Request) -> Response:
        request_id = uuid.uuid4().hex
        try:
            principal = _principal(request)
            grant = grants(principal)
            async with limiter.admit(principal):
                own = await run_in_threadpool(_own, engine, principal.kid, timezone)
            body = {**own, "capabilities": capabilities(grant, unpriced)}
            return JSONResponse(body, headers={**NO_STORE_HEADERS, REQUEST_ID: request_id})
        except Exception as error:  # every refusal is rendered by the registry, never as a stack trace
            return error_response(error, request_id)
        except asyncio.CancelledError as cancel:  # as on a call: only a stop past its grace is answered
            return stopped(cancel, request_id, c.MSG_STOPPING_READ)

    return Route(ME_PATH, me, methods=["GET"])


def capabilities(grant: ServedGrant, unpriced: str) -> dict[str, Any]:
    """What ``grant`` lets its key call: ``backends`` is ``None`` when it may use any backend this Gateway serves,
    else each backend a call may name. The grant matches a call by registry name, so an entry spelled otherwise
    (``search:exa``) allows nothing and is left out, as are ``auto`` and the other routers."""
    named = None if grant.providers is None else {one for one in grant.providers if backend(one) == one}
    cap = grant.max_cost_micros
    return {
        "methods": [method for method in METHODS if grant.methods is None or method in grant.methods],
        "backends": None if named is None else sorted(named - grant.refused - DELEGATING_PROVIDERS),
        "max_cost_per_call_micros": cap,
        "max_cost_per_call_usd": None if cap is None else usd(cap),
        "unpriced": unpriced,
    }


def _own(engine: Engine, kid: str, timezone: str) -> dict[str, Any]:
    key = key_by_kid(engine, kid)
    if key is None:  # deleted since the key cache last read it
        raise AuthError(AuthCode.INVALID_KEY)
    shown = {"kid": key.kid, "name": key.name, "team": key.team, "owner": key.owner}
    return {"key": shown, "budgets": [budget_view(one) for one in read_usage(engine, kid, timezone=timezone)]}
