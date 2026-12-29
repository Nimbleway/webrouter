"""One browser session, owned by a task that outlives the request that opened it.

The task holds the budget, leases the router whose credentials opened the session, opens it, waits for its end,
releases it and settles, in that order. So no request, finished or cancelled, can leave a session open or unpaid. It
ends when the caller closes it, after :data:`IDLE_SECONDS` without an action, :data:`SESSION_MINUTES` after its open
began, when its page is lost, when its hold is gone, or when the Gateway stops.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import logging
from collections.abc import Callable, Iterator

from sqlalchemy import Engine

from web_router import AsyncWebRouter
from web_router.exceptions import WebRouterError
from web_router.mcp.browsers import BrowserSessions
from web_router.mcp.masking import masking_too
from web_router.mcp.navigation import NavigationPolicy
from web_router.providers.base import AsyncBrowserHandle
from web_router.routing.settlement import never_started
from web_router.types_errors import TARGET_GONE_STATUSES
from web_router_gateway.auth import Principal
from web_router_gateway.browser import constants as c
from web_router_gateway.browser.meter import Meter, captcha_fee, minute_price
from web_router_gateway.browser.vendors import vendor_for
from web_router_gateway.browser.worker_session import WorkerSession
from web_router_gateway.browser.workers import WorkerPool
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.config.schema_browser import WORKERS
from web_router_gateway.execution.constants import HOLD_RENEW_SECONDS
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.grants import Grant
from web_router_gateway.execution.pipeline import Executor
from web_router_gateway.periodic import every

log = logging.getLogger(__name__)


class Session:
    """One key's session. ``pages`` is the library's table holding only this one, so no error of it names another."""

    def __init__(
        self,
        config: GatewayConfig,
        executor: Executor,
        engine: Engine,
        principal: Principal,
        grant: Grant,
        request_id: str,
        clock: Callable[[], float],
        solve_captchas: bool,
        workers: WorkerPool | None,
    ) -> None:
        self.id: str | None = None
        self.team = principal.team
        self.released = False
        """Whether the vendor confirmed the session's end; when it did not, all of the hold is charged."""
        self.settled = False
        """Whether the charge is known to be recorded; when it is not, all of the hold may be charged later."""
        self.pages = BrowserSessions(
            idle_timeout=c.IDLE_SECONDS, max_sessions=1, clock=clock, policy=self._policy, max_text=c.MAX_PAGE_TEXT
        )
        self._config, self._executor, self._engine = config, executor, engine
        self._principal, self._grant, self._request_id = principal, grant, request_id
        self._clock, self._workers = clock, workers
        self._captcha = config.browser.captcha if solve_captchas else None
        self._router: AsyncWebRouter | None = None
        self._handle: AsyncBrowserHandle | None = None
        self._refused = False
        self._ending = asyncio.Event()
        self._opened: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.task = asyncio.create_task(self._run())

    @property
    def usable(self) -> bool:
        """Whether the session is open: not still opening, nor ending while its release and settlement run."""
        return self.id is not None and len(self.pages) > 0 and not self._ending.is_set()

    async def opened(self) -> None:
        """Wait for the open, or raise why it was refused.

        Cancelling the wait ends the session. A client that hangs up cancels nothing: its session stays open.
        """
        try:
            await asyncio.shield(self._opened)
        except asyncio.CancelledError:
            self._opened.add_done_callback(lambda opened: opened.exception())  # nobody is left to hear a refusal
            self.end()
            raise

    def end(self) -> None:
        """Have the task release and settle the session, cutting off an action still running."""
        self._ending.set()

    async def close(self) -> None:
        """End the session and wait until it is settled."""
        self.end()
        await asyncio.shield(self.task)

    @contextlib.contextmanager
    def masking(self) -> Iterator[None]:
        """Within it, the keys of the router that serves the session are masked, as in any other call's answer."""
        assert self._router is not None  # the task leases it before it opens the session a caller can find
        with masking_too(self._router._config, self._router._vendor_credentials):
            yield

    async def _run(self) -> None:
        try:
            async with self._executor.lease(self._grant.unrouted()) as router:
                self._router, vendor = router, vendor_for(self._config, self._grant, router, self._captcha)
                price, fee = minute_price(vendor, self._config.browser.workers), captcha_fee(self._captcha)
                meter = Meter(self._engine, self._config, self._principal, self._request_id, vendor, price, fee)
                # Counted from before the hold is taken, so the session ends before a hold no renewal reached expires.
                deadline = self._clock() + c.SESSION_SECONDS
                await asyncio.to_thread(meter.reserve, self._grant)
                await self._serve(router, meter, deadline)
        except Exception as error:
            if self._opened.done():
                log.error("a browser session ended on an unexpected %s", type(error).__name__)
            else:
                self._opened.set_exception(error)

    async def _serve(self, router: AsyncWebRouter, meter: Meter, deadline: float) -> None:
        """Open the session under its hold, wait for its end, then release and settle it, whatever happened."""
        started = self._clock()
        renewing = asyncio.create_task(self._keep_held(meter))
        try:
            await self._open(router, meter.vendor)
            await self._until_ended(deadline)
        finally:
            self.released = await self._release()
            if self._handle is not None and not self.released:
                log.warning("%s did not confirm the end of a browser session; its full hold is charged", meter.vendor)
            seconds = self._handle.lasted if isinstance(self._handle, WorkerSession) else self._clock() - started
            renewing.cancel()
            self.settled = await asyncio.to_thread(
                meter.settle, seconds, opened=self.id is not None, refused=self._refused, released=self.released
            )

    async def _keep_held(self, meter: Meter) -> None:
        """Renew the hold, trying again after a store error; end the session once the hold is gone."""
        await every(HOLD_RENEW_SECONDS, meter.renew, what="renew a browser session's hold")
        self.end()

    async def _open(self, router: AsyncWebRouter, vendor: str) -> None:
        if self._ending.is_set():  # cancelled, or the Gateway is stopping, before the vendor was asked
            self._refused = True
            raise ExecutionError(ExecutionCode.GATEWAY_BUSY)

        async def opener() -> AsyncBrowserHandle:
            if self._workers and vendor == WORKERS:
                self._handle = await self._workers.open(self._ending)
            else:
                solve = self._captcha is not None
                self._handle = await router.open_browser(vendor, timeout=c.SESSION_SECONDS, solve_captchas=solve)
            return self._handle

        try:
            self.id = await self.pages.open(opener)
        except Exception as error:  # its text can quote the vendor's answer, and with it a session URL
            log.warning("%s gave no browser session to use: %s", vendor, type(error).__name__)
            unopened = self._handle is None  # otherwise the vendor runs a session, whatever failed after it
            if unopened and vendor == WORKERS:  # none took it, or not before the library's limit: nobody bills for it
                self._refused = True
                raise ExecutionError(ExecutionCode.GATEWAY_BUSY) from None
            # never_started leaves 404 and 410 out, as a vendor may bill a page it found gone. Here no session exists.
            gone = getattr(error, "status_code", None) in TARGET_GONE_STATUSES
            self._refused = unopened and isinstance(error, WebRouterError) and (gone or never_started(error))
            failed = ExecutionError(ExecutionCode.VENDOR_ERROR)
            failed.message = c.MSG_OPEN_REFUSED if self._refused else c.MSG_OPEN_FAILED if unopened else c.MSG_UNUSABLE
            raise failed from None
        self._opened.set_result(None)

    async def _until_ended(self, deadline: float) -> None:
        while not self._ending.is_set() and len(self.pages) and (left := deadline - self._clock()) > 0:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._ending.wait(), min(left, c.CHECK_SECONDS))
            await self.pages.reap()

    async def _release(self) -> bool:
        """Whether the vendor confirmed the session's end. One that failed to, or is still under way, is asked again."""
        await self.pages.aclose()
        if self._handle is None:
            return False
        try:
            await self._handle.release()
        except Exception as error:  # its text can quote the vendor's answer, and with it a session URL
            log.warning("ending a browser session failed: %s", type(error).__name__)
        return bool(self._handle.released)

    def _policy(self, cdp_url: str) -> NavigationPolicy:
        """The library's rules for a session, with the Gateway's settings in place of the process environment's."""
        allowed = self._config.policy.default.allow_private_networks
        rules = NavigationPolicy.for_session(cdp_url, allow_files=False, allow_private=allowed)
        return dataclasses.replace(rules, sites=self._captcha.sites if self._captcha else ())
