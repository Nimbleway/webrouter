"""The sync router's warning when it is called on a thread that is running an event loop.

A :class:`~web_router.WebRouter` call blocks its thread until it returns; on a
thread running an event loop that is every other task on the loop held still
for the length of the call, with nothing to say why. The call still runs: a
script that does this on purpose works as before, and the warning names the fix.
"""

from __future__ import annotations

import asyncio
import sys
import warnings

from web_router.constants_production import MSG_SYNC_ROUTER_IN_LOOP

_PACKAGE = __name__.partition(".")[0]


def _callers_level() -> int:
    """The ``stacklevel``, for a warning :func:`warn_if_in_loop` gives, of the first line outside this package.

    Counted on each call: a method reaches the warning through more or fewer frames of ours (the cache's, say).
    """
    level, frame = 1, sys._getframe(1)
    while frame.f_back is not None and frame.f_globals.get("__name__", "").partition(".")[0] == _PACKAGE:
        level, frame = level + 1, frame.f_back
    return level


def warn_if_in_loop(method: str) -> None:
    """Warn, as a :class:`RuntimeWarning` at the caller's line, when this thread is running an event loop."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return
    warnings.warn(MSG_SYNC_ROUTER_IN_LOOP.format(method=method), RuntimeWarning, stacklevel=_callers_level())
