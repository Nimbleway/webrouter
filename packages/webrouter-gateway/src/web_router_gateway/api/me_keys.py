"""``/v1/me/keys``: a team member makes, lists and deletes their own virtual keys with their ``wrm_`` credential.

These routes have an app of their own behind a guard that takes member credentials alone, so a virtual key can
never make another key, and a member credential opens no other route of this listener. The holder's team and
name come from the credential: no request can name another member or team.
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

from web_router_gateway.admin import members
from web_router_gateway.admin.bodies import as_text, only
from web_router_gateway.admin.errors import AdminError
from web_router_gateway.admin.teams import Locked
from web_router_gateway.api import constants as c
from web_router_gateway.api.me import ME_PATH
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.api.routes import (
    REQUEST_ID,
    Handler,
    _body,
    _principal,
    error_response,
    stopped,
)
from web_router_gateway.audit.recorder import Actor, perform
from web_router_gateway.auth import Principal
from web_router_gateway.errors import NO_STORE_HEADERS
from web_router_gateway.limits import Limiter

ME_KEYS_PATH = ME_PATH + "/keys"
ME_KEY_PATH = ME_KEYS_PATH + "/{name}"
CREATE_FIELDS = frozenset({"name"})


def member_routes(engine: Engine, limiter: Limiter, timezone: str, locked: Locked) -> list[Route]:
    """The routes over ``engine``; each takes the credential's and its team's permits, as a call takes its key's.

    ``locked`` are the teams gateway.yaml sets.
    """

    def change(holder: Principal, action: str, operation: Callable[..., Any], *values: Any) -> Any:
        """``operation(team, kid, *values)`` for the holder, recorded as theirs."""
        actor = Actor("member", holder.kid, holder.actor, holder.team)
        return perform(engine, actor, action, operation, str(holder.team), holder.kid, *values)

    def create(holder: Principal, name: str) -> Response:
        token, shown = change(holder, "key.create", members.create_own, name, locked)
        return JSONResponse({"key": token, **shown}, status_code=201)  # the only answer that carries the secret

    def listed(holder: Principal) -> Response:
        return JSONResponse(members.list_own(engine, str(holder.team), holder.kid, timezone))

    def disable(holder: Principal, name: str) -> Response:
        change(holder, "key.disable", members.disable_own, name)
        return Response(status_code=204)

    return [
        Route(ME_KEYS_PATH, _endpoint(limiter, create), methods=["POST"]),
        Route(ME_KEYS_PATH, _endpoint(limiter, listed), methods=["GET"]),
        Route(ME_KEY_PATH, _endpoint(limiter, disable), methods=["DELETE"]),
    ]


def is_member_path(path: str) -> bool:
    return path == ME_KEYS_PATH or path.startswith(ME_KEYS_PATH + "/")


def _endpoint(limiter: Limiter, work: Callable[..., Response]) -> Handler:
    """An endpoint running ``work(holder, *path values, *body fields)`` in a thread."""

    async def handle(request: Request) -> Response:
        request_id = uuid.uuid4().hex
        try:
            values: list[Any] = list(request.path_params.values())
            if request.method == "POST":
                values.append(as_text(only(await _body(request), CREATE_FIELDS).get("name")))
            holder = _principal(request)
            async with limiter.admit(holder):
                answer = await run_in_threadpool(work, holder, *values)
            answer.headers.update({**NO_STORE_HEADERS, REQUEST_ID: request_id})
            return answer
        except AdminError as refused:  # the same refusal, under this listener's code and status
            return error_response(ApiError(ApiCode(refused.code.value), refused.message), request_id)
        except Exception as error:  # every refusal is rendered by the registry, never as a stack trace
            return error_response(error, request_id)
        except asyncio.CancelledError as cancel:  # as on a call: only a stop past its grace is answered
            return stopped(cancel, request_id, c.MSG_STOPPING_KEYS)

    return handle
