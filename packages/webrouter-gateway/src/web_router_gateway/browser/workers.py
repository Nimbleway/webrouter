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
        self._addresses, self._tls, self._clock = settings.addresses, _tls(Path(settings.certificates)), clock

    async def open(self, ending: asyncio.Event) -> AsyncBrowserHandle:
        """A session on a worker that was free, asking each at least once, for :data:`~c.WORKER_WAIT_SECONDS` or longer.

        Raises:
            ExecutionError: ``gateway_busy``, when none took it in time or ``ending`` was set meanwhile.
        """
        loop = asyncio.get_running_loop()
        began, session = loop.time(), None
        refusals: dict[str, str] = {}
        try:
            while not ending.is_set():
                session = await self._ask_each(ending, refusals)
                if session or loop.time() - began >= c.WORKER_WAIT_SECONDS:
                    break
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(ending.wait(), c.WORKER_RETRY_SECONDS)
        finally:  # also when the caller gave up waiting
            if session is None and not ending.is_set():
                reasons = "; ".join(f"{address} {why}" for address, why in refusals.items())
                log.warning(c.LOG_NO_WORKER, loop.time() - began, reasons)
        if session is None:
            raise ExecutionError(ExecutionCode.GATEWAY_BUSY)
        return cast(AsyncBrowserHandle, session)  # which has the members the library uses

    async def _ask_each(self, ending: asyncio.Event, refusals: dict[str, str]) -> WorkerSession | None:
        """The session of the first worker to take it. Why each other did not is left in ``refusals``."""
        for address in random.sample(self._addresses, len(self._addresses)):  # so one that is down delays few
            if ending.is_set():
                break
            refusals[address] = c.NOT_ANSWERED
            session = WorkerSession(address, self._tls, self._clock)
            try:
                await session.open()
                return session
            except NotTaken as refusal:
                refusals[address] = str(refusal)
        return None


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
