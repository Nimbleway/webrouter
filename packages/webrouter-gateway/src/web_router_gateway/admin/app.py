"""The admin REST API, ``/admin/v1/keys``: served by the admin listener only, behind ``wra_`` keys.

The app checks the ``wra_`` key itself, so wherever it ends up mounted only a usable admin key gets
through. Database work runs in a thread so the event loop keeps serving.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import Engine
from starlette.applications import Starlette
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from web_router_gateway.admin import operations
from web_router_gateway.admin.errors import AdminCode, AdminError
from web_router_gateway.auth import Authenticator, KeyAuthMiddleware, KeyCache, Plane
from web_router_gateway.errors import REQUEST_ID_HEADER, error_body

ADMIN_PREFIX = "/admin"
KEYS = f"{ADMIN_PREFIX}/v1/keys"
MSG_BAD_BODY = "send a JSON object with the fields this route documents"
MAX_BODY_BYTES = 64 * 1024  # an admin body holds a name, an owner and a few budgets
MSG_BODY_TOO_LARGE = f"an admin request body is at most {MAX_BODY_BYTES} bytes"
# Not repeated: the field names a caller sent could be anything, a pasted secret included.
MSG_UNKNOWN_FIELD = "an unknown field was sent; this takes only: {fields}"
CREATE_FIELDS = frozenset({"name", "owner", "budgets", "allowed_cidrs"})
BUDGET_FIELDS = frozenset({"period", "limit_usd", "hard"})
PUT_FIELDS = frozenset({"limit_usd", "hard"})
Handler = Callable[[Request], Awaitable[JSONResponse]]


def build_admin_app(engine: Engine, cache: KeyCache, *, timezone: str | None = None) -> KeyAuthMiddleware:
    """The admin routes over ``engine``, behind the admin plane's key check at their own boundary.

    Data keys, revoked or expired admin keys, and missing or malformed credentials are refused
    before any route runs, even when the app is mounted inside another application.
    """

    async def create(request: Request) -> JSONResponse:
        body = _only(await _body(request), CREATE_FIELDS)
        limits = [_spec(item) for item in _list(body.get("budgets", []))]
        name, owner = _text(body.get("name")), None if body.get("owner") is None else _text(body.get("owner"))
        cidrs = [_text(entry) for entry in _list(body.get("allowed_cidrs", []))]
        token, view = await run_in_threadpool(
            operations.create, engine, name, owner=owner, limits=limits, allowed_cidrs=cidrs, timezone=timezone
        )
        # The only response that ever carries the secret; it is not stored and cannot be read again.
        return JSONResponse({"key": token, **view}, status_code=201)

    async def usage(request: Request) -> JSONResponse:
        name = request.path_params["name"]
        return JSONResponse(await run_in_threadpool(operations.usage, engine, name, timezone=timezone))

    def switch(enabled: bool) -> Handler:
        async def endpoint(request: Request) -> JSONResponse:
            name = request.path_params["name"]
            return JSONResponse(await run_in_threadpool(operations.set_enabled, engine, name, enabled))

        return endpoint

    async def budget(request: Request) -> JSONResponse:
        name, period = request.path_params["name"], request.path_params["period"]
        limit: str | None = None
        hard: bool | None = None  # not stated: the budget keeps its setting
        if request.method == "PUT":
            body = _only(await _body(request), PUT_FIELDS)
            limit = _amount(body.get("limit_usd"))
            hard = None if body.get("hard") is None else _flag(body.get("hard"))
        view = await run_in_threadpool(operations.set_budget, engine, name, period, limit, hard=hard, timezone=timezone)
        return JSONResponse(view)

    routes = [
        Route(KEYS, create, methods=["POST"]),
        Route(KEYS + "/{name}/usage", usage, methods=["GET"]),
        Route(KEYS + "/{name}/disable", switch(False), methods=["POST"]),
        Route(KEYS + "/{name}/enable", switch(True), methods=["POST"]),
        Route(KEYS + "/{name}/budgets/{period}", budget, methods=["PUT", "DELETE"]),
    ]
    app = Starlette(routes=routes, exception_handlers={AdminError: _refusal})
    return KeyAuthMiddleware(app, Authenticator(Plane.ADMIN, cache), open_paths=frozenset())


async def _refusal(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AdminError):  # registered for AdminError only
        raise exc
    request_id = uuid.uuid4().hex
    headers = {REQUEST_ID_HEADER.decode(): request_id}
    return JSONResponse(error_body(exc.code.value, exc.message, request_id), status_code=exc.status, headers=headers)


def _invalid() -> AdminError:
    return AdminError(AdminCode.INVALID_REQUEST, MSG_BAD_BODY)


async def _body(request: Request) -> dict[str, Any]:
    """The request's JSON object, read in chunks and refused once it passes :data:`MAX_BODY_BYTES`."""
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > MAX_BODY_BYTES:  # checked before copying, so one huge chunk is never kept
            raise AdminError(AdminCode.BODY_TOO_LARGE, MSG_BODY_TOO_LARGE)
        raw += chunk
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError, RecursionError):  # nesting deeper than the parser can follow
        raise _invalid() from None
    if not isinstance(body, dict):
        raise _invalid()
    return body


def _only(body: dict[str, Any], fields: frozenset[str]) -> dict[str, Any]:
    """``body`` if every key is one of ``fields``: a misspelt field must not be dropped silently."""
    if not body.keys() <= fields:
        raise AdminError(AdminCode.INVALID_REQUEST, MSG_UNKNOWN_FIELD.format(fields=", ".join(sorted(fields))))
    return body


def _list(value: object) -> list[Any]:
    if not isinstance(value, list):
        raise _invalid()
    return value


def _text(value: object) -> str:
    if not isinstance(value, str):
        raise _invalid()
    return value


def _flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise _invalid()
    return value


def _amount(value: object) -> str:
    """A dollar amount as text or a JSON number; :func:`budgets.limit_micros` checks its value."""
    if not isinstance(value, (str, int, float)):
        raise _invalid()
    return str(value)


def _spec(item: object) -> operations.BudgetSpec:
    if not isinstance(item, dict):
        raise _invalid()
    _only(item, BUDGET_FIELDS)
    return operations.budget_spec(
        _text(item.get("period")), _amount(item.get("limit_usd")), hard=_flag(item.get("hard", True))
    )
