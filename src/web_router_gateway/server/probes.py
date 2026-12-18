"""Liveness and readiness on both listeners: unauthenticated, and saying no more than a status word.

``/healthz`` answers while the process runs. ``/readyz`` answers 200 once the store is open and its
schema accepted, and 503 again from the moment the process is asked to stop.
"""

from __future__ import annotations

from dataclasses import dataclass

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from web_router_gateway.server.constants import (
    HEALTH_PATH,
    READY_PATH,
    STATUS_DRAINING,
    STATUS_OK,
    STATUS_READY,
    STATUS_STARTING,
)

UNAVAILABLE = 503


@dataclass
class Health:
    """What the probes report; both listeners share one."""

    ready: bool = False
    draining: bool = False


def _routes(health: Health) -> list[Route]:
    async def healthz(_request: Request) -> JSONResponse:
        return JSONResponse({"status": STATUS_OK})

    async def readyz(_request: Request) -> JSONResponse:
        if health.draining:
            return JSONResponse({"status": STATUS_DRAINING}, status_code=UNAVAILABLE)
        if not health.ready:
            return JSONResponse({"status": STATUS_STARTING}, status_code=UNAVAILABLE)
        return JSONResponse({"status": STATUS_READY})

    return [Route(HEALTH_PATH, healthz, methods=["GET"]), Route(READY_PATH, readyz, methods=["GET"])]


def data_app(health: Health) -> Starlette:
    """The data listener: the routes a team's keys call. Only the probes so far."""
    return Starlette(routes=_routes(health))


def admin_app(health: Health) -> Starlette:
    """The admin listener, on its own socket so it can stay off the public network. Only the probes so far."""
    return Starlette(routes=_routes(health))
