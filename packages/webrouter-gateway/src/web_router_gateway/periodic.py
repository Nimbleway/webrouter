"""Run a blocking step every few seconds in a worker thread, in the background, until it is done or cancelled."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from functools import partial

from web_router_gateway.observability.threads import in_daemon_thread

log = logging.getLogger(__name__)

STOP_SECONDS = 12.0
"""How long a stop waits for a step of the server's own: enough for a budget alert being sent, which takes at most
10 seconds, to be recorded."""
MSG_GAVE_UP = "gave up waiting to %s"


async def every(
    seconds: float,
    step: Callable[..., object],
    *args: object,
    what: str,
    at_start: bool = False,
    server_job: bool = False,
) -> None:
    """Run ``step(*args)`` in a worker thread every ``seconds`` until it returns ``False`` or this is cancelled.

    The first run waits one interval, or none with ``at_start``. Only ``False`` itself stops it: ``None`` or a count
    of 0 does not. A step that raises is logged as ``could not <what>`` and runs again at the next interval.

    ``server_job`` is for the few jobs that run until the server stops, never for one timer per call: each step gets
    a daemon thread of its own, and a cancel waits up to :data:`STOP_SECONDS` for it, then leaves it. The process can
    then exit during the step, so it must be safe to cut off anywhere, as one that writes only in transactions is.
    """
    run = partial(_bounded, what) if server_job else asyncio.to_thread
    if not at_start:
        await asyncio.sleep(seconds)
    while True:
        try:
            if await run(step, *args) is False:
                return
        except Exception:
            log.warning("could not %s", what, exc_info=True)
        await asyncio.sleep(seconds)


async def _bounded(what: str, step: Callable[..., object], *args: object) -> object:
    running = in_daemon_thread(partial(step, *args), name="periodic")
    try:
        return await asyncio.shield(running)
    except asyncio.CancelledError:
        await asyncio.wait([running], timeout=STOP_SECONDS)
        if not running.done():
            log.warning(MSG_GAVE_UP, what)
        raise
