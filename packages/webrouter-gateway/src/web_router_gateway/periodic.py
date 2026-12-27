"""Run a blocking step every few seconds in a daemon thread, in the background, until it is done or cancelled."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from functools import partial

from web_router_gateway.observability.threads import in_daemon_thread

log = logging.getLogger(__name__)

STOP_SECONDS = 12.0
"""How long a cancelled loop waits for the step it is running: enough for a budget alert being sent, which takes at
most 10 seconds, to be recorded."""


async def every(seconds: float, step: Callable[..., object], *args: object, what: str, at_start: bool = False) -> None:
    """Run ``step(*args)`` in a thread every ``seconds`` until it returns ``False`` or this is cancelled.

    The first run waits one interval, or none with ``at_start``. Only ``False`` itself stops it: ``None`` or a count
    of 0 does not. A step that raises is logged as ``could not <what>`` and runs again at the next interval.

    Cancelled during a step, this waits up to :data:`STOP_SECONDS` for it, then leaves it to its thread, which does not
    keep the process alive. So a step must be safe to cut off anywhere, as one that writes only in transactions is.
    """
    if not at_start:
        await asyncio.sleep(seconds)
    while True:
        try:
            running = in_daemon_thread(partial(step, *args), name="periodic")
            if await asyncio.shield(running) is False:
                return
        except asyncio.CancelledError:
            await asyncio.wait([running], timeout=STOP_SECONDS)
            if not running.done():
                log.warning("gave up waiting to %s", what)
            raise
        except Exception:
            log.warning("could not %s", what, exc_info=True)
        await asyncio.sleep(seconds)
