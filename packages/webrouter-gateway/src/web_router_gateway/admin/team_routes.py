"""The admin REST routes for teams, their members, member credentials and service accounts, under ``/admin/v1/teams``.

A team or member route calls the same operation the CLI runs, so both refuse and answer alike.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from web_router_gateway.admin import members, service_accounts, teams
from web_router_gateway.admin.bodies import as_amount, as_text, as_whole, invalid, only, read_body, storable
from web_router_gateway.audit.routes import perform_for
from web_router_gateway.errors import NO_STORE_HEADERS

ADMIN_V1 = "/admin/v1"
TEAMS = f"{ADMIN_V1}/teams"
ACCOUNTS = TEAMS + "/{team}/service-accounts"
CREDENTIAL = TEAMS + "/{team}/member-credentials/{member:path}"
CREDENTIAL_FIELDS = frozenset({"budget", "max_keys", "expires_in_days"})
CREDENTIAL_BUDGET_FIELDS = frozenset({"period", "limit_usd"})
Endpoint = Callable[[Request], Awaitable[Response]]


def team_routes(engine: Engine, locked: teams.Locked) -> list[Route]:
    """The routes over ``engine``; ``locked`` are the teams gateway.yaml sets."""

    def run(work: Callable[..., Any], *fields: str, status: int = 200, action: str | None = None) -> Endpoint:
        """An endpoint calling ``work(engine, *path values, *body fields, locked)`` in a thread.

        One that changes something names its ``action``, for the audit log.
        """

        async def endpoint(request: Request) -> Response:
            body = only(await read_body(request), frozenset(fields)) if fields else {}
            texts = [*request.path_params.values(), *(as_text(body.get(name)) for name in fields)]
            values = [storable(text) for text in texts]
            if action is None:
                shown = await run_in_threadpool(work, engine, *values, locked)
            else:
                shown = await perform_for(request, engine, action, work, *values, locked)
            if shown is None:
                return Response(status_code=204)
            return JSONResponse({"items": shown} if isinstance(shown, list) else shown, status_code=status)

        return endpoint

    return [
        Route(TEAMS, run(teams.create_team, "id", status=201, action="team.create"), methods=["POST"]),
        Route(TEAMS, run(teams.list_teams), methods=["GET"]),
        Route(TEAMS + "/{team}", run(teams.read_team), methods=["GET"]),
        Route(TEAMS + "/{team}", run(teams.delete_team, action="team.delete"), methods=["DELETE"]),
        Route(TEAMS + "/{team}/members", run(teams.add_member, "member", action="member.add"), methods=["POST"]),
        Route(CREDENTIAL, _issue_route(engine, locked), methods=["POST"]),
        Route(CREDENTIAL, run(members.revoke, action="member_credential.revoke"), methods=["DELETE"]),
        Route(
            TEAMS + "/{team}/members/{member:path}",
            run(teams.remove_member, action="member.remove"),
            methods=["DELETE"],
        ),
        Route(
            ACCOUNTS,
            run(service_accounts.create, "name", status=201, action="service_account.create"),
            methods=["POST"],
        ),
        Route(ACCOUNTS, run(service_accounts.list_in), methods=["GET"]),
        Route(
            ACCOUNTS + "/{name}/revoke", run(service_accounts.revoke, action="service_account.revoke"), methods=["POST"]
        ),
    ]


def _issue_route(engine: Engine, locked: teams.Locked) -> Endpoint:
    """The endpoint that issues a member credential."""

    async def issue(request: Request) -> Response:
        body = only(await read_body(request), CREDENTIAL_FIELDS)
        budget = body.get("budget")
        if not isinstance(budget, dict):
            raise invalid()
        only(budget, CREDENTIAL_BUDGET_FIELDS)
        token, view = await perform_for(
            request,
            engine,
            "member_credential.issue",
            members.issue,
            *(storable(str(value)) for value in request.path_params.values()),
            period=as_text(budget.get("period")),
            limit_usd=as_amount(budget.get("limit_usd")),
            max_keys=as_whole(body.get("max_keys", members.DEFAULT_KEYS)),
            days=as_whole(body.get("expires_in_days", members.DEFAULT_DAYS)),
            locked=locked,
        )
        # The only answer that ever carries the secret.
        return JSONResponse({"key": token, **view}, status_code=201, headers=NO_STORE_HEADERS)

    return issue
