"""Run a blocking step every few seconds in a worker thread, in the background, until it is done or cancelled."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable

log = logging.getLogger(__name__)


async def every(seconds: float, step: Callable[..., object], *args: object, what: str, at_start: bool = False) -> None:
    """Run ``step(*args)`` in a worker thread every ``seconds`` until it returns ``False`` or this is cancelled.

    The first run waits one interval, or none with ``at_start``. Only ``False`` itself stops it: ``None`` or a count
    of 0 does not. A step that raises is logged as ``could not <what>`` and runs again at the next interval.
    """
    if not at_start:
        await asyncio.sleep(seconds)
    while True:
        try:
            if await asyncio.to_thread(step, *args) is False:
                return
        except Exception:
            log.warning("could not %s", what, exc_info=True)
        await asyncio.sleep(seconds)
