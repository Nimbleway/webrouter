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
from web_router.exceptions import ConfigurationError, WebRouterError
from web_router.mcp.browsers import BrowserSessions
from web_router.mcp.masking import masking_too
from web_router.mcp.navigation import NavigationPolicy
from web_router.providers.base import AsyncBrowserHandle
from web_router.routing.settlement import never_started
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.auth import Principal
from web_router_gateway.browser import constants as c
from web_router_gateway.browser.meter import SECONDS_PER_MINUTE, Meter, minute_price
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.execution.constants import HOLD_RENEW_SECONDS
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.grants import Grant
from web_router_gateway.execution.pipeline import Executor
from web_router_gateway.periodic import every

log = logging.getLogger(__name__)

SESSION_SECONDS = c.SESSION_MINUTES * SECONDS_PER_MINUTE


class Session:
    """One session of a key. ``pages`` is the library's table holding only this one, so no error of it names another."""

    def __init__(
        self,
        config: GatewayConfig,
        executor: Executor,
        engine: Engine,
        principal: Principal,
        grant: Grant,
        request_id: str,
        clock: Callable[[], float],
        claim: str,
    ) -> None:
        self.kid, self.claim = principal.kid, claim
        self.id: str | None = None
        self.released = False
        """Whether the vendor confirmed the session's end; when it did not, all of the hold is charged."""
        self.pages = BrowserSessions(
            idle_timeout=c.IDLE_SECONDS, max_sessions=1, clock=clock, policy=self._policy, max_text=c.MAX_PAGE_TEXT
        )
        self._config, self._executor, self._engine = config, executor, engine
        self._principal, self._grant, self._request_id = principal, grant, request_id
        self._clock, self._started, self._deadline = clock, 0.0, 0.0
        self._handle: AsyncBrowserHandle | None = None
        self._router: AsyncWebRouter  # this and the meter are set before the session opens, so before one can find it
        self._meter: Meter
        self._ending, self.asked = asyncio.Event(), False
        """``asked``: whether the vendor may have opened a session, so not before it is asked nor once it refused."""
        self._opened: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.task = asyncio.create_task(self._run())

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

    def closing(self) -> bool:
        """Whether the end of an opened session has begun: it was asked for, or the page was ended as idle or lost."""
        return self._ending.is_set() or not len(self.pages)

    async def close(self) -> None:
        """End the session and wait until it is settled."""
        self.end()
        await asyncio.shield(self.task)

    def seconds_left(self) -> int:
        """How long the session may still live at most: an idle one is closed sooner."""
        return max(int(self._deadline - self._clock()), 0)

    def cost_micros(self) -> int:
        """What the session would be charged if it ended now and its vendor confirmed it."""
        return self._meter.begun(self._clock() - self._started)

    @contextlib.contextmanager
    def masking(self) -> Iterator[None]:
        """Within it, the keys of the router that serves the session are masked, as in any other call's answer."""
        with masking_too(self._router._config, self._router._vendor_credentials):
            yield

    async def _run(self) -> None:
        try:
            async with self._executor.lease(self._grant) as router:
                self._router, vendor = router, self._vendor(router)
                self._meter = meter = Meter(
                    self._engine, self._config, self._principal, self._request_id, vendor, minute_price(vendor)
                )
                # Counted from before the hold is taken, so the session ends before a hold no renewal reached expires.
                self._deadline = self._clock() + SESSION_SECONDS
                await asyncio.to_thread(meter.reserve, self._grant)
                await self._serve(router, meter)
        except Exception as error:
            if self._opened.done():
                log.error("a browser session ended on an unexpected %s", type(error).__name__)
            else:
                self._opened.set_exception(error)

    async def _serve(self, router: AsyncWebRouter, meter: Meter) -> None:
        """Open the session under its hold, wait for its end, then release and settle it, whatever happened."""
        self._started = self._clock()
        renewing = asyncio.create_task(self._keep_held(meter))
        try:
            await self._open(router, meter.vendor)
            await self._until_ended()
        finally:
            self.released = await self._release()
            if self._handle is not None and not self.released:
                log.warning("%s did not confirm the end of a browser session; its full hold is charged", meter.vendor)
            seconds = self._clock() - self._started
            renewing.cancel()
            await asyncio.to_thread(
                meter.settle, seconds, opened=self.id is not None, refused=not self.asked, released=self.released
            )

    async def _keep_held(self, meter: Meter) -> None:
        """Renew the hold, trying again after a store error; end the session once the hold is gone."""
        await every(HOLD_RENEW_SECONDS, meter.renew, what="renew a browser session's hold")
        self.end()

    async def _open(self, router: AsyncWebRouter, vendor: str) -> None:
        if self._ending.is_set():  # cancelled, or the Gateway is stopping, before the vendor was asked
            raise ExecutionError(ExecutionCode.GATEWAY_BUSY)

        async def opener() -> AsyncBrowserHandle:
            self._handle = await router.open_browser(vendor, timeout=SESSION_SECONDS, solve_captchas=False)
            return self._handle

        self.asked = True
        try:
            self.id = await self.pages.open(opener)
        except Exception as error:  # its text can quote the vendor's answer, and with it a session URL
            log.warning("%s did not open a browser session: %s", vendor, type(error).__name__)
            self.asked = not (isinstance(error, WebRouterError) and never_started(error))
            failed = ExecutionError(ExecutionCode.PROVIDER_ERROR)
            failed.message = c.MSG_OPEN_FAILED if self.asked else c.MSG_OPEN_REFUSED
            raise failed from None
        self._opened.set_result(None)

    async def _until_ended(self) -> None:
        while not self.closing() and (left := self._deadline - self._clock()) > 0:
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

    def _vendor(self, router: AsyncWebRouter) -> str:
        """The first configured vendor the grant reaches and the credential set holds."""
        for vendor in self._config.browser.vendors:
            if self._grant.reaches(vendor):
                with contextlib.suppress(ConfigurationError):  # the set holds no credential for it
                    router.get_browser_provider(vendor)
                    return vendor
        raise ApiError(ApiCode.NO_BACKEND_CONFIGURED, c.MSG_NO_VENDOR)

    def _policy(self, cdp_url: str) -> NavigationPolicy:
        """The library's rules for a session, with the Gateway's settings in place of the process environment's."""
        allowed = self._config.policy.default.allow_private_networks
        return dataclasses.replace(NavigationPolicy.for_session(cdp_url, allow_files=False), allow_private=allowed)
