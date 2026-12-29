"""Record an admin REST route's change under the admin key that called it."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from sqlalchemy import Engine
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request

from web_router_gateway.audit.recorder import Actor, perform


async def perform_for(
    request: Request, engine: Engine, action: str, operation: Callable[..., Any], *values: Any, **options: Any
) -> Any:
    """:func:`.recorder.perform` in a thread, as the admin key that sent ``request``."""
    caller = request.state.principal
    actor = Actor("admin", caller.kid, caller.actor)
    return await run_in_threadpool(perform, engine, actor, action, operation, *values, **options)
