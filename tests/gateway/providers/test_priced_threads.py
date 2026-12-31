"""A priced plain-function decider runs on a thread of its own: one that hangs keeps no worker the budget needs."""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from web_router import RouteDecision, RouteRequest
from web_router_gateway.routing import deciding
from web_router_gateway.routing.priced import Priced

ASKED: contextvars.ContextVar[str] = contextvars.ContextVar("asked", default="")
REQ = RouteRequest(prompt="q", candidates=(), deadline_s=5.0)


def _held(_price: float) -> Any:
    return lambda: None


async def _ask(route: Any) -> None:
    """Ask a priced ``route`` and stop waiting for it after 0.1 s, as the library does at the deadline."""
    with deciding(_held), contextlib.suppress(TimeoutError):
        await asyncio.wait_for(Priced(route, 0.5).aroute(REQ), 0.1)


async def test_hung_deciders_leave_the_pool_free_for_budget_writes() -> None:
    loop, released = asyncio.get_running_loop(), threading.Event()
    loop.set_default_executor(pool := ThreadPoolExecutor(max_workers=2))
    seen: list[str] = []

    def hung(_req: RouteRequest) -> RouteDecision:
        seen.append(ASKED.get())
        released.wait()
        return RouteDecision(attempts=[])

    ASKED.set("this call")
    try:
        await asyncio.gather(*(_ask(hung) for _ in range(3)))  # more than the pool has workers
        assert await asyncio.wait_for(asyncio.to_thread(lambda: "written"), 1.0) == "written"
    finally:
        released.set()
        pool.shutdown(wait=False)
    assert seen == ["this call"] * 3  # each ran in a copy of the caller's context


async def test_a_coroutine_handed_back_after_the_deadline_is_closed() -> None:
    released, answered = threading.Event(), threading.Event()

    async def late() -> RouteDecision:
        return RouteDecision(attempts=[])

    answer = late()

    def slow(_req: RouteRequest) -> Any:
        released.wait()
        answered.set()
        return answer

    await _ask(slow)
    released.set()
    await asyncio.to_thread(answered.wait, 1.0)
    for _ in range(100):
        if answer.cr_frame is None:
            break
        await asyncio.sleep(0.01)
    assert answer.cr_frame is None, "closed, never left unawaited"
