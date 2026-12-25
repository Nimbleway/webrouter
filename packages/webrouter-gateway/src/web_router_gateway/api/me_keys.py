"""``/v1/me/keys``: a team member makes, lists and deletes their own virtual keys with their ``wrm_`` credential.

These routes have an app of their own behind a guard that takes member credentials alone, so a virtual key can
never make another key, and a member credential opens no other route of this listener. The holder's team and
name come from the credential: no request can name another member or team.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from web_router_gateway.admin import members
from web_router_gateway.admin.teams import Locked
from web_router_gateway.api import constants as c
from web_router_gateway.api.me import ME_PATH, endpoint
from web_router_gateway.audit.recorder import Actor, perform
from web_router_gateway.auth import Principal
from web_router_gateway.limits import Limiter

ME_KEYS_PATH = ME_PATH + "/keys"
ME_KEY_PATH = ME_KEYS_PATH + "/{name}"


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
        Route(ME_KEYS_PATH, endpoint(limiter, create, c.MSG_STOPPING_KEYS, "name"), methods=["POST"]),
        Route(ME_KEYS_PATH, endpoint(limiter, listed, c.MSG_STOPPING_KEYS), methods=["GET"]),
        Route(ME_KEY_PATH, endpoint(limiter, disable, c.MSG_STOPPING_KEYS), methods=["DELETE"]),
    ]


def is_member_path(path: str) -> bool:
    return path == ME_KEYS_PATH or path.startswith(ME_KEYS_PATH + "/")
