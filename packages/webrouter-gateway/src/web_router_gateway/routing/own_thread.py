"""A plain-function router run on a thread of its own, so one that hangs keeps no worker the budget writes need."""

from __future__ import annotations

import asyncio
import contextvars
import inspect
import threading
from collections.abc import Callable
from concurrent.futures import Future
from typing import Any, Final

THREAD_NAME: Final = "gateway-priced-router"


async def on_own_thread(route: Callable[[Any], Any], req: Any) -> Any:
    """``route(req)`` on a daemon thread, in a copy of the caller's context.

    The shared pool also writes holds and settlements, so a decider that hangs past its deadline must not keep one
    of its workers. A coroutine it hands back once the caller has stopped waiting is closed, never left unawaited.
    """
    future: Future[Any] = Future()
    context = contextvars.copy_context()

    def run() -> None:
        if not future.set_running_or_notify_cancel():
            return
        try:
            future.set_result(route(req))
        except Exception as error:  # the router's own failure, reported through the future
            future.set_exception(error)

    threading.Thread(target=context.run, args=(run,), name=THREAD_NAME, daemon=True).start()
    try:
        return await asyncio.wrap_future(future)
    except asyncio.CancelledError:
        future.add_done_callback(_close_late)
        raise


def _close_late(future: Future[Any]) -> None:
    if not future.cancelled() and future.exception() is None and inspect.iscoroutine(answer := future.result()):
        answer.close()
