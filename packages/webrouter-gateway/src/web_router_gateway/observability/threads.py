"""Blocking work the probes and the scrape wait on, run where a hang can never hold up the process's exit."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Callable
from functools import partial
from typing import Any, TypeVar

T = TypeVar("T")


def in_daemon_thread(call: Callable[[], T], name: str) -> asyncio.Future[T]:
    """Run ``call`` on its own daemon thread. Await the result through :func:`asyncio.shield`."""
    loop = asyncio.get_running_loop()
    future: asyncio.Future[T] = loop.create_future()
    future.add_done_callback(_consume)

    def run() -> None:
        try:
            settle = partial(future.set_result, call())
        except BaseException as exc:
            settle = partial(future.set_exception, exc)
        with contextlib.suppress(RuntimeError):  # the loop closed while the call hung
            loop.call_soon_threadsafe(settle)

    threading.Thread(target=run, name=name, daemon=True).start()
    return future


def _consume(future: asyncio.Future[Any]) -> None:
    """Read a late outcome, so one that ends after its caller gave up logs no warning."""
    if not future.cancelled():
        future.exception()
