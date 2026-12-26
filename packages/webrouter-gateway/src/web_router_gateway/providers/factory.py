"""The Gateway's router pool: async routers over gateway.yaml's credential sets, closed on the loop that runs them."""

from __future__ import annotations

import asyncio
import functools
import logging
from collections.abc import Mapping

from sqlalchemy import Engine

from web_router import AsyncWebRouter
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.constants_providers import MSG_CLOSE_FAILED
from web_router_gateway.providers.credentials import CredentialResolver, ResolvedSet
from web_router_gateway.providers.keys import PoolKey
from web_router_gateway.providers.outbound import check_outbound
from web_router_gateway.providers.pool import RouterPool
from web_router_gateway.providers.routers import build_router, check_key

_log = logging.getLogger(__name__)


class LoopCloser:
    """Closes retired async routers on the event loop that leased them, from whichever thread retires them.

    Close the pool and await :meth:`wait` before that loop ends: once it has, a used router's clients cannot be
    closed cleanly on any loop, and the attempt made then is logged if it fails.
    """

    def __init__(self) -> None:
        self._loop: asyncio.AbstractEventLoop | None = None
        self._pending: set[asyncio.Task[None]] = set()

    def watch(self) -> None:
        """Remember the running loop, if any, as the one to close routers on: call it where routers are built."""
        self._loop = _running_loop() or self._loop

    def __call__(self, router: AsyncWebRouter) -> None:
        running = _running_loop()
        owner = self._loop if self._loop is not None and not self._loop.is_closed() else None
        if running is not None and owner in (None, running):
            self._schedule(router)
        elif owner is not None:
            owner.call_soon_threadsafe(self._schedule, router)
        else:
            asyncio.run(router.aclose())

    def _schedule(self, router: AsyncWebRouter) -> None:
        task = asyncio.get_running_loop().create_task(router.aclose())
        self._pending.add(task)
        task.add_done_callback(self._done)

    def _done(self, task: asyncio.Task[None]) -> None:
        self._pending.discard(task)
        if not task.cancelled() and task.exception() is not None:
            _log.error(MSG_CLOSE_FAILED, exc_info=task.exception())

    async def wait(self) -> None:
        """Wait for every close already scheduled, as the Gateway shuts down."""
        await asyncio.sleep(0)  # a close another thread queued for this loop joins the set in a callback: let it run
        while self._pending:
            await asyncio.gather(*self._pending, return_exceptions=True)
            await asyncio.sleep(0)  # a finished close reports and leaves the set in a callback: let it run


def _running_loop() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _build(closer: LoopCloser, config: GatewayConfig, key: PoolKey, resolved: ResolvedSet) -> AsyncWebRouter:
    closer.watch()
    return build_router(AsyncWebRouter, config, resolved, key.profile)


def gateway_pool(
    config: GatewayConfig,
    environ: Mapping[str, str] | None = None,
    closer: LoopCloser | None = None,
    engine: Engine | None = None,
) -> RouterPool[AsyncWebRouter, ResolvedSet]:
    """A pool of async routers, each holding one credential set of ``config`` and reading no key from the environment.

    ``environ`` is where ``env:`` references are read, the process environment by default; only the variables
    gateway.yaml's credentials name are ever read from it. The routers' HTTP clients take their proxy and CA
    from the process environment, and one they could not use raises ``GatewayConfigError`` here. ``engine`` is the
    database that holds the ``stored: true`` credentials: its master key is checked here, so a missing or wrong
    one raises :class:`~web_router_gateway.secrets.SecretsError` before any router is leased.
    """
    check_outbound()
    resolver = CredentialResolver(config, environ, engine)
    closer = closer or LoopCloser()
    return RouterPool(
        resolver.resolve,
        functools.partial(_build, closer, config),
        closer,
        check=functools.partial(check_key, config),
    )
