"""``GET /v1/me``: the calling key's own identity, what it may call, and its budgets this period.

The route reads only the key the caller authenticated with, found by its key id, so no request can name another key
or team. It shows no credential set and no vendor credential, and no team's spend. Budgets are the admin's own
usage view of the key (:func:`~web_router_gateway.admin.views.budget_view`), read in ``budgets.timezone``.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from web_router_gateway.admin.budgets import read_usage
from web_router_gateway.admin.keys import key_by_kid
from web_router_gateway.admin.views import budget_view, usd
from web_router_gateway.api.routes import METHODS, NO_STORE_HEADERS, REQUEST_ID, _principal, error_response
from web_router_gateway.auth import AuthCode, AuthError
from web_router_gateway.execution import Grant, Grants
from web_router_gateway.limits import Limiter

ME_PATH = "/v1/me"


def me_route(engine: Engine, grants: Grants, limiter: Limiter, *, unpriced: str, timezone: str) -> Route:
    """The ``GET`` route; ``grants`` must be the executor's own, so it shows what a call would be allowed."""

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

    return Route(ME_PATH, me, methods=["GET"])


def capabilities(grant: Grant, unpriced: str) -> dict[str, Any]:
    """What ``grant`` lets its key call: ``backends`` is ``None`` when it may use any backend this Gateway serves."""
    refused: frozenset[str] = getattr(grant, "refused", frozenset())
    cap = grant.max_cost_micros
    return {
        "methods": [method for method in METHODS if grant.methods is None or method in grant.methods],
        "backends": None if grant.providers is None else sorted(grant.providers - refused),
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
