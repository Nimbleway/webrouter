"""``GET /v1/me``: the calling key's own identity, what it may call, and its budgets this period.

The route reads only the key the caller authenticated with, found by its key id, so no request can name another key
or team. It shows no credential set and no vendor credential, and no team's spend. Budgets are the admin's own
usage view of the key (:func:`~web_router_gateway.admin.views.budget_view`), read in the budget time zone.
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

from web_router_gateway.admin.bodies import as_text, only
from web_router_gateway.admin.budgets import read_usage
from web_router_gateway.admin.errors import AdminError
from web_router_gateway.admin.keys import key_by_kid
from web_router_gateway.admin.views import budget_view, usd
from web_router_gateway.api import constants as c
from web_router_gateway.api.backends import ServedGrant
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.api.routes import METHODS, REQUEST_ID, Handler, _body, _principal, error_response, stopped
from web_router_gateway.auth import AuthCode, AuthError, Principal
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.constants_providers import BROWSER_METHOD
from web_router_gateway.errors import NO_STORE_HEADERS
from web_router_gateway.execution.windows import team_budget_used_up
from web_router_gateway.limits import Limiter

ME_PATH = "/v1/me"


def me_route(
    engine: Engine, grants: Callable[[Principal], ServedGrant], limiter: Limiter, config: GatewayConfig
) -> Route:
    """The ``GET`` route; ``grants`` must be the executor's own, so it shows what a call would be allowed. Once
    admitted, a read fails on a grant a call would fail to read (a team without credentials)."""

    def me(principal: Principal) -> Response:
        grant = grants(principal)
        own = _own(engine, config, principal)
        return JSONResponse({**own, "capabilities": capabilities(grant, config)})

    return Route(ME_PATH, endpoint(limiter, me, c.MSG_STOPPING_READ), methods=["GET"])


def endpoint(limiter: Limiter, work: Callable[..., Response], stopping: str, field: str | None = None) -> Handler:
    """An endpoint running ``work(holder, *path values, body field)`` in a thread, on one of the holder's permits.

    ``field`` is the one text field a body holds, and ``stopping`` is what a call cut off by a stop is told.
    """

    async def handle(request: Request) -> Response:
        request_id = uuid.uuid4().hex
        try:
            values: list[Any] = list(request.path_params.values())
            if field is not None:
                values.append(as_text(only(await _body(request), frozenset({field})).get(field)))
            holder = _principal(request)
            async with limiter.admit(holder, lane=False):  # no provider is called
                answer = await run_in_threadpool(work, holder, *values)
            answer.headers.update({**NO_STORE_HEADERS, REQUEST_ID: request_id})
            return answer
        except AdminError as refused:  # the same refusal, under this listener's code and status
            return error_response(ApiError(ApiCode(refused.code.value), refused.message), request_id)
        except Exception as error:  # every refusal is rendered by the registry, never as a stack trace
            return error_response(error, request_id)
        except asyncio.CancelledError as cancel:  # as on a call: only a stop past its grace is answered
            return stopped(cancel, request_id, stopping)

    return handle


def capabilities(grant: ServedGrant, config: GatewayConfig) -> dict[str, Any]:
    """What ``grant`` lets its key call, by the grant's own rules: ``backends`` is ``None`` when it does not narrow
    them."""
    methods = (*METHODS, BROWSER_METHOD) if config.browser.enabled else METHODS
    named = grant.callable_backends()
    cap = grant.max_cost_micros
    return {
        "methods": grant.callable_methods(methods),
        "backends": None if named is None else sorted(named),
        "max_cost_per_call_micros": cap,
        "max_cost_per_call_usd": None if cap is None else usd(cap),
        "unpriced": config.policy.default.unpriced,
    }


def _own(engine: Engine, config: GatewayConfig, principal: Principal) -> dict[str, Any]:
    key = key_by_kid(engine, principal.kid)
    if key is None:  # deleted since the key cache last read it
        raise AuthError(AuthCode.INVALID_KEY)
    zone, now = config.budgets.timezone, datetime.now(UTC)
    with engine.connect() as connection:
        team_used_up = team_budget_used_up(connection, config, principal.team, now)
    shown = {"kid": key.kid, "name": key.name, "team": key.team, "owner": key.owner}
    shown["service_account"] = key.service_account
    budgets = [budget_view(one) for one in read_usage(engine, principal.kid, timezone=zone, now=now)]
    return {"key": shown, "budgets": budgets, "team_budget_used_up": team_used_up}
