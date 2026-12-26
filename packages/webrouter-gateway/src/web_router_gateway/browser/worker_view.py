"""The Gateway's end of a worker's live view."""

from __future__ import annotations

import asyncio
import contextlib
import ssl
from collections.abc import AsyncIterator

from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from web_router_gateway.browser import constants as c


@contextlib.asynccontextmanager
async def worker_view(url: str, tls: ssl.SSLContext) -> AsyncIterator[ClientConnection]:
    """The live view of the session at ``url``. On the way out the worker still gets all that the person sent."""
    connection = connect(
        "wss" + url.removeprefix("https") + "/view",
        ssl=tls,
        proxy=None,
        compression=None,  # pictures are compressed already
        max_size=c.MAX_PICTURE,
        max_queue=2,  # so a slow viewer slows the worker down, and no old pictures pile up here
        open_timeout=c.WORKER_VIEW_SECONDS,
    )
    async with connection as worker:
        try:
            yield worker
        finally:
            unread = asyncio.create_task(_discard(worker))  # or its answer to the close waits behind them
            try:
                await worker.close()
            finally:
                unread.cancel()


async def _discard(worker: ClientConnection) -> None:
    with contextlib.suppress(ConnectionClosed):
        async for _ in worker:
            pass
