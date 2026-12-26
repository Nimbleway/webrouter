"""The browser workers as a place to open sessions: the operator's own containers, at the operator's own price.

A worker is an address that takes one session and then goes away, so nothing here remembers which are free: each is
asked, and says itself whether it took the session. No two callers, in this process or in another replica, can get the
same one.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import ssl
import time
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import cast

from web_router.providers.base import AsyncBrowserHandle
from web_router_gateway.browser import constants as c
from web_router_gateway.browser.worker_session import NotTaken, WorkerSession
from web_router_gateway.browser_worker.constants import TLS_CA, TLS_CERT, TLS_KEY
from web_router_gateway.config.schema_browser import Workers
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError

log = logging.getLogger(__name__)


class WorkerPool:
    """Opens each session on whichever worker takes it."""

    def __init__(self, settings: Workers, *, clock: Callable[[], float] = time.monotonic) -> None:
        self.minute_usd = Decimal(str(settings.minute_usd))
        self._addresses, self._tls, self._clock = settings.addresses, _tls(Path(settings.certificates)), clock

    async def open(self, ending: asyncio.Event) -> AsyncBrowserHandle:
        """A session on a worker that was free, waiting up to :data:`~c.WORKER_WAIT_SECONDS` for one.

        Raises:
            ExecutionError: ``gateway_busy``, when none took it in time or ``ending`` was set meanwhile.
        """
        loop = asyncio.get_running_loop()
        giving_up = loop.time() + c.WORKER_WAIT_SECONDS
        refusals: dict[str, NotTaken] = {}
        while not ending.is_set():
            for address in random.sample(self._addresses, len(self._addresses)):  # so one that is down delays few
                if ending.is_set():
                    break
                session = WorkerSession(address, self._tls, self._clock)
                try:
                    await session.open()
                    return cast(AsyncBrowserHandle, session)  # which has the members the library uses
                except NotTaken as refusal:
                    refusals[address] = refusal
                if loop.time() >= giving_up:
                    log.warning(
                        c.LOG_NO_WORKER,
                        c.WORKER_WAIT_SECONDS,
                        "; ".join(f"{one} {why}" for one, why in refusals.items()),
                    )
                    raise ExecutionError(ExecutionCode.GATEWAY_BUSY)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(ending.wait(), c.WORKER_RETRY_SECONDS)
        raise ExecutionError(ExecutionCode.GATEWAY_BUSY)


def _tls(folder: Path) -> ssl.SSLContext:
    """What proves this Gateway to a worker, and checks that the worker is the one its address names."""
    try:
        context = ssl.create_default_context(cafile=str(folder / TLS_CA))
        context.load_cert_chain(folder / TLS_CERT, folder / TLS_KEY)
    except OSError as exc:  # which an SSLError is
        names = ", ".join((TLS_CA, TLS_CERT, TLS_KEY))
        reason = exc.strerror or type(exc).__name__
        raise GatewayConfigError(c.MSG_BAD_CERTIFICATES.format(folder=folder, reason=reason, names=names)) from exc
    return context
