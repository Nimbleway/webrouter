"""``GET /v1/me``: the calling key's own identity, what it may call, and its budgets this period.

The route reads only the key the caller authenticated with, found by its key id, so no request can name another key
or team. It shows no credential set and no vendor credential, and no team's or member's spend. Budgets are the
admin's own usage view of the key (:func:`~web_router_gateway.admin.views.budget_view`), read in ``budgets.timezone``.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from web_router_gateway.admin.budgets import read_usage
from web_router_gateway.admin.keys import key_by_kid
from web_router_gateway.admin.views import budget_view, usd
from web_router_gateway.api import constants as c
from web_router_gateway.api.backends import ServedGrant
from web_router_gateway.api.routes import METHODS, REQUEST_ID, _principal, error_response, stopped
from web_router_gateway.auth import AuthCode, AuthError, Principal
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.errors import NO_STORE_HEADERS
from web_router_gateway.execution.windows import member_budget_used_up, team_budget_used_up
from web_router_gateway.limits import Limiter

ME_PATH = "/v1/me"


def me_route(
    engine: Engine, grants: Callable[[Principal], ServedGrant], limiter: Limiter, config: GatewayConfig
) -> Route:
    """The ``GET`` route; ``grants`` must be the executor's own, so it shows what a call would be allowed, and a
    grant a call would fail to read (a team without credentials) fails this read the same way."""

    async def me(request: Request) -> Response:
        request_id = uuid.uuid4().hex
        try:
            principal = _principal(request)
            grant = grants(principal)
            async with limiter.admit(principal):
                own = await run_in_threadpool(_own, engine, config, principal)
            body = {**own, "capabilities": capabilities(grant, config.policy.default.unpriced)}
            return JSONResponse(body, headers={**NO_STORE_HEADERS, REQUEST_ID: request_id})
        except Exception as error:  # every refusal is rendered by the registry, never as a stack trace
            return error_response(error, request_id)
        except asyncio.CancelledError as cancel:  # as on a call: only a stop past its grace is answered
            return stopped(cancel, request_id, c.MSG_STOPPING_READ)

    return Route(ME_PATH, me, methods=["GET"])


def capabilities(grant: ServedGrant, unpriced: str) -> dict[str, Any]:
    """What ``grant`` lets its key call, by the grant's own rules: ``backends`` is ``None`` when it does not narrow
    them."""
    named = grant.callable_backends()
    cap = grant.max_cost_micros
    return {
        "methods": grant.callable_methods(METHODS),
        "backends": None if named is None else sorted(named),
        "max_cost_per_call_micros": cap,
        "max_cost_per_call_usd": None if cap is None else usd(cap),
        "unpriced": unpriced,
    }


def _own(engine: Engine, config: GatewayConfig, principal: Principal) -> dict[str, Any]:
    key = key_by_kid(engine, principal.kid)
    if key is None:  # deleted since the key cache last read it
        raise AuthError(AuthCode.INVALID_KEY)
    zone, now = config.budgets.timezone, datetime.now(UTC)
    with engine.connect() as connection:
        used_up = {
            "team_budget_used_up": team_budget_used_up(connection, config, principal.team, now),
            "member_budget_used_up": member_budget_used_up(connection, config, key.team, key.issued_by, now),
        }
    shown = {"kid": key.kid, "name": key.name, "team": key.team, "owner": key.owner}
    budgets = [budget_view(one) for one in read_usage(engine, principal.kid, timezone=zone, now=now)]
    return {"key": shown, "budgets": budgets, **used_up}
