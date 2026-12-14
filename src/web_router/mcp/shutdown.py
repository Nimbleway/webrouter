"""Bound browser cleanup on MCP shutdown and process signals."""

from __future__ import annotations

import os
import signal
from typing import TYPE_CHECKING

import anyio

from web_router.constants import MCP_BROWSER_SHUTDOWN_TIMEOUT, MCP_SHUTDOWN_SIGNALS, MCP_SIGNAL_EXIT_BASE

if TYPE_CHECKING:
    from web_router.mcp.tools import WebRouterTools


async def shutdown(tools: WebRouterTools) -> None:
    with anyio.move_on_after(MCP_BROWSER_SHUTDOWN_TIMEOUT, shield=True):
        await tools.aclose()


async def exit_on_signal(tools: WebRouterTools) -> None:
    """On the first shutdown signal, release every session and exit, so a killed server bills nothing.

    Without a handler SIGTERM ends the process where it stands, and every
    browser it held keeps running. Cancelling the protocol loop instead is not
    enough: the SDK reads stdin on a worker thread that cancellation waits for,
    and that read returns only when the client writes or hangs up. So the
    release runs here, and the process then exits with the conventional
    128 + signal number status rather than waiting on a read that may never end.
    """
    signals = [getattr(signal, name) for name in MCP_SHUTDOWN_SIGNALS if hasattr(signal, name)]
    try:
        with anyio.open_signal_receiver(*signals) as received:
            async for signum in received:
                # Still inside the receiver, so a second signal cannot cut the release short.
                await shutdown(tools)
                os._exit(MCP_SIGNAL_EXIT_BASE + int(signum))
    except NotImplementedError:
        # Windows' event loop cannot receive signals; stdin closing still ends the session.
        return
