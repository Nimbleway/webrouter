"""A limit on how long one blocking call may take in all."""

from __future__ import annotations

import contextvars
import threading
from collections.abc import Callable
from concurrent.futures import Future, wait
from typing import TypeVar

_ResultT = TypeVar("_ResultT")


def within(seconds: float, call: Callable[[], _ResultT]) -> _ResultT:
    """What ``call`` returns or raises, if it ends within ``seconds``.

    httpx limits each read and not their sum, so a host that sends a byte at a time, headers included, would hold the
    caller. ``call`` therefore runs in a thread that is left behind when it is late, and must do no harm there.

    Raises:
        TimeoutError: if ``call`` is late.
    """
    outcome: Future[_ResultT] = Future()

    def run() -> None:
        try:
            outcome.set_result(call())
        except BaseException as exc:
            outcome.set_exception(exc)

    # In the caller's context, which says whether the environment is read: an error's advice depends on it.
    threading.Thread(target=contextvars.copy_context().run, args=(run,), daemon=True).start()
    finished, _ = wait([outcome], seconds)
    if not finished:  # Not outcome.done(): one that ends after the wait is late too.
        raise TimeoutError
    return outcome.result()
