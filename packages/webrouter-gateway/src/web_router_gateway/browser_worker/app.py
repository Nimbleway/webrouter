"""The worker's HTTP API, which only a Gateway holding a client certificate reaches.

A failed call answers ``{"error": {"type": ..., "detail": ...}}``. For a page action that failed, ``type`` is the name
of the library's exception, so the Gateway can raise the same one.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from web_router.exceptions import BrowserActionError, WebRouterError
from web_router_gateway.body import readable
from web_router_gateway.browser_worker.actions import ACTIONS, OpenSession
from web_router_gateway.browser_worker.constants import (
    ERROR_BAD_REQUEST,
    ERROR_BUSY,
    ERROR_NO_ROUTE,
    ERROR_NO_SESSION,
    ERROR_NOT_IN_CONTROL,
    ERROR_NOT_OPENED,
    ERROR_REFUSED,
    ERROR_TAKEOVER_REFUSED,
    MSG_BUSY,
    MSG_NO_SESSION,
    MSG_NOT_IN_CONTROL,
    MSG_TAKEOVER_REFUSED,
    SESSION_ID_PATTERN,
)
from web_router_gateway.browser_worker.control import AgentNotInControl, TakeoverRefused
from web_router_gateway.browser_worker.session import AddressRefused, NoSuchSession, OnlySession, WorkerBusy
from web_router_gateway.browser_worker.view_route import view_route


def build_app(session: OnlySession) -> Starlette:
    """The routes over ``session``."""

    async def health(_request: Request) -> Response:
        return JSONResponse({"free": session.free}, status_code=200 if session.free else 503)

    async def open_session(request: Request) -> Response:
        session_id = request.path_params["session_id"]
        if not re.fullmatch(SESSION_ID_PATTERN, session_id):
            return _error(404, ERROR_NO_SESSION, MSG_NO_SESSION)
        await session.open(session_id, OpenSession.model_validate_json(await request.body()))
        return Response(status_code=201)

    async def act(request: Request) -> Response:
        name = request.path_params["action"]
        kind = ACTIONS.get(name)
        if kind is None:
            raise HTTPException(404)
        result = await session.act(
            request.path_params["session_id"], name, kind.model_validate_json(await request.body())
        )
        texts = {name: readable(value) for name, value in result if isinstance(value, str)}
        return Response(result.model_copy(update=texts).model_dump_json(), media_type="application/json")

    async def take_over(request: Request) -> Response:
        await (await session.control(request.path_params["session_id"])).take_over()
        return Response(status_code=204)

    async def hand_back(request: Request) -> Response:
        await (await session.control(request.path_params["session_id"])).hand_back()
        return Response(status_code=204)

    async def close_session(request: Request) -> Response:
        await session.close(request.path_params["session_id"])
        return Response(status_code=204, headers={"Connection": "close"})  # an open one would delay the exit

    app = Starlette(
        routes=[
            Route("/healthz", health, methods=["GET"]),
            Route("/session/{session_id}", open_session, methods=["POST"]),
            Route("/session/{session_id}", close_session, methods=["DELETE"]),
            Route("/session/{session_id}/takeover", take_over, methods=["POST"]),
            Route("/session/{session_id}/handback", hand_back, methods=["POST"]),
            view_route(session),
            Route("/session/{session_id}/{action}", act, methods=["POST"]),
        ],
        exception_handlers=_refusals(),
    )
    app.router.redirect_slashes = False  # a path is one of these or it is not found
    return app


def _refusals() -> dict[Any, Callable[[Request, Exception], Response]]:
    """What answers each exception a route raises."""
    return {
        HTTPException: _no_route,
        ValidationError: _malformed,
        ValueError: lambda _request, exc: _error(400, ERROR_BAD_REQUEST, str(exc)),
        WorkerBusy: lambda _request, _exc: _error(409, ERROR_BUSY, MSG_BUSY),
        NoSuchSession: lambda _request, _exc: _error(404, ERROR_NO_SESSION, MSG_NO_SESSION),
        AgentNotInControl: lambda _request, _exc: _error(409, ERROR_NOT_IN_CONTROL, MSG_NOT_IN_CONTROL),
        TakeoverRefused: lambda _request, _exc: _error(409, ERROR_TAKEOVER_REFUSED, MSG_TAKEOVER_REFUSED),
        AddressRefused: lambda _request, exc: _error(403, ERROR_REFUSED, str(exc)),
        BrowserActionError: _action_failed,
        WebRouterError: lambda _request, exc: _error(503, ERROR_NOT_OPENED, str(exc)),
    }


def _no_route(_request: Request, exc: Exception) -> Response:
    assert isinstance(exc, HTTPException)
    response = _error(exc.status_code, ERROR_NO_ROUTE, exc.detail)
    response.headers.update(exc.headers or {})
    return response


def _malformed(_request: Request, exc: Exception) -> Response:
    # Not str(exc), which quotes what was sent: text to type can be a password.
    assert isinstance(exc, ValidationError)
    wrong = "; ".join(f"{'.'.join(map(str, error['loc']))}: {error['msg']}" for error in exc.errors())
    return _error(400, ERROR_BAD_REQUEST, wrong)


def _action_failed(_request: Request, exc: Exception) -> Response:
    # The detail alone: the message names this container's own browser session, which means nothing outside it.
    assert isinstance(exc, BrowserActionError)
    return _error(422, type(exc).__name__, exc.detail)


def _error(status: int, kind: str, detail: str) -> Response:
    return JSONResponse({"error": {"type": kind, "detail": readable(detail)}}, status_code=status)
