"""The admin REST API, ``/admin/v1``: served by the admin listener only, behind ``wra_`` keys.

Key routes live here; teams and service accounts in :mod:`.team_routes`. The app checks the ``wra_``
key itself, so wherever it ends up mounted only a usable admin key gets through. Database work runs
in a thread so the event loop keeps serving.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection

from sqlalchemy import Engine
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from web_router_gateway.admin import operations
from web_router_gateway.admin.bodies import (
    MAX_BODY_BYTES,
    as_flag,
    as_list,
    as_text,
    invalid,
    maybe_text,
    only,
    read_body,
    refusal,
    storable,
)
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.admin.keys import DEFAULT_TEAM
from web_router_gateway.admin.team_routes import ADMIN_V1, team_routes
from web_router_gateway.audit.recorder import KEY_SWITCH
from web_router_gateway.audit.routes import audit_route, perform_for
from web_router_gateway.auth import Authenticator, KeyAuthMiddleware, KeyCache, Plane

KEYS = f"{ADMIN_V1}/keys"
AUDIT = f"{ADMIN_V1}/audit"
CREATE_FIELDS = frozenset({"name", "owner", "budgets", "allowed_cidrs", "team", "service_account"})
BUDGET_FIELDS = frozenset({"period", "limit_usd", "hard"})
PUT_FIELDS = frozenset({"limit_usd", "hard"})
MSG_TWO_TEAMS = "the body's team and ?team= differ: name the team once"
__all__ = ["KEYS", "MAX_BODY_BYTES", "build_admin_app"]
Handler = Callable[[Request], Awaitable[JSONResponse]]


def build_admin_app(
    engine: Engine, cache: KeyCache, *, timezone: str | None = None, locked_teams: Collection[str] = ()
) -> KeyAuthMiddleware:
    """The admin routes over ``engine``, behind the admin plane's key check at their own boundary.

    Data keys, revoked or expired admin keys, and missing or malformed credentials are refused
    before any route runs, even when the app is mounted inside another application. ``locked_teams``
    are the teams gateway.yaml sets, which these routes may not create or delete. A key route works on
    the key of that name in the ``team`` query parameter's team, by default the default team; a new key
    takes its team from the body's ``team`` or from ``?team=``.
    """

    async def usage(request: Request) -> JSONResponse:
        name, team = request.path_params["name"], _team(request)
        return JSONResponse(await run_in_threadpool(operations.usage, engine, name, timezone=timezone, team=team))

    def switch(enabled: bool) -> Handler:
        async def endpoint(request: Request) -> JSONResponse:
            name, team = request.path_params["name"], _team(request)
            action = KEY_SWITCH[enabled]
            view = await perform_for(request, engine, action, operations.set_enabled, name, enabled, team, locked_teams)
            return JSONResponse(view)

        return endpoint

    async def budget(request: Request) -> JSONResponse:
        name, period = request.path_params["name"], request.path_params["period"]
        limit: str | None = None
        hard: bool | None = None  # not stated: the budget keeps its setting
        if request.method == "PUT":
            body = only(await read_body(request), PUT_FIELDS)
            limit = _amount(body.get("limit_usd"))
            hard = None if body.get("hard") is None else as_flag(body.get("hard"))
        settings = {"hard": hard, "timezone": timezone, "team": _team(request)}
        view = await perform_for(request, engine, "key.budget", operations.set_budget, name, period, limit, **settings)
        return JSONResponse(view)

    routes = [
        Route(KEYS, _create(engine, timezone, locked_teams), methods=["POST"]),
        Route(KEYS + "/{name}/usage", usage, methods=["GET"]),
        Route(KEYS + "/{name}/disable", switch(False), methods=["POST"]),
        Route(KEYS + "/{name}/enable", switch(True), methods=["POST"]),
        Route(KEYS + "/{name}/budgets/{period}", budget, methods=["PUT", "DELETE"]),
        *team_routes(engine, locked_teams),
        audit_route(AUDIT, engine),
    ]
    app = Starlette(routes=routes, exception_handlers={AdminError: refusal})
    return KeyAuthMiddleware(app, Authenticator(Plane.ADMIN, cache), open_paths=frozenset())


def _create(engine: Engine, timezone: str | None, locked_teams: Collection[str]) -> Handler:
    async def create(request: Request) -> JSONResponse:
        body = only(await read_body(request), CREATE_FIELDS)
        limits = [_spec(item) for item in as_list(body.get("budgets", []))]
        cidrs = [as_text(entry) for entry in as_list(body.get("allowed_cidrs", []))]
        token, view = await perform_for(
            request,
            engine,
            "key.create",
            operations.create,
            as_text(body.get("name")),
            limits=limits,
            allowed_cidrs=cidrs,
            timezone=timezone,
            team=_new_key_team(request, body),
            locked=locked_teams,
            owner=maybe_text(body.get("owner")),
            service_account=maybe_text(body.get("service_account")),
        )
        # The only response that ever carries the secret; it is not stored and cannot be read again.
        return JSONResponse({"key": token, **view}, status_code=201)

    return create


def _new_key_team(request: Request, body: dict[str, object]) -> str:
    """The body's ``team``, else ``?team=`` (an empty one is a team id too), else the default team."""
    query = request.query_params.get("team")
    team = storable(as_text(body.get("team", DEFAULT_TEAM if query is None else query)))
    if query is not None and team != query:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_TWO_TEAMS)
    return team


def _team(request: Request) -> str:
    return storable(str(request.query_params.get("team", DEFAULT_TEAM)))


def _amount(value: object) -> str:
    """A dollar amount as text or a JSON number; :func:`budgets.limit_micros` checks its value."""
    if not isinstance(value, (str, int, float)):
        raise invalid()
    return str(value)


def _spec(item: object) -> operations.BudgetSpec:
    if not isinstance(item, dict):
        raise invalid()
    only(item, BUDGET_FIELDS)
    return operations.budget_spec(
        as_text(item.get("period")), _amount(item.get("limit_usd")), hard=as_flag(item.get("hard", True))
    )
