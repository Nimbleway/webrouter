"""The one connection a worker has to its page: the agent's, or a person's, and never both."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from typing import TYPE_CHECKING

from web_router.exceptions import BrowserActionError
from web_router.mcp.navigation import NavigationGuard, NavigationPolicy
from web_router.providers.base import AsyncBrowserHandle
from web_router_gateway.browser_worker.constants import BLANK_PAGE, EMPTY_SECONDS, TAKEOVER_SECONDS
from web_router_gateway.browser_worker.person import PersonGuard
from web_router_gateway.browser_worker.quiet import Brake
from web_router_gateway.browser_worker.refusals import hide_refusals

if TYPE_CHECKING:
    from playwright.async_api import Page, Playwright


class Link:
    """Holds the browser, and the page as whoever drives it is connected to it."""

    def __init__(self, handle: AsyncBrowserHandle, lost: Callable[[], object]) -> None:
        """
        Args:
            handle: The browser. The agent's actions run through it.
            lost: Called when the page crashes or closes, as when the browser itself dies.
        """
        self.handle = handle
        self.page: Page | None = None
        self._brake: Brake | None = None
        self._lost = lost
        self._person: tuple[Playwright, PersonGuard] | None = None

    async def connect(self) -> None:
        """Connect the agent, under a guard of its own.

        Raises:
            BrowserActionError: if the page cannot be driven.
        """
        self.guard = guard = NavigationGuard(NavigationPolicy(allow_private=False))

        async def connected(page: Page) -> None:
            brake = await self._joined(page)
            hide_refusals(page, guard)
            await guard.install(page)
            self.page, self._brake = page, brake

        self.handle.on_connect(connected)
        await self.handle.read()  # any action connects. A snapshot would give out refs the agent has not seen

    async def to_agent(self) -> None:
        """Connect the agent in place of whoever is connected. Its refs from before are gone."""
        await self._swap()
        with contextlib.suppress(BrowserActionError, TimeoutError):  # its next action connects, or says why it cannot
            async with asyncio.timeout(TAKEOVER_SECONDS):
                await self.connect()

    async def to_person(self) -> Page:
        """Connect a person in place of whoever is connected, who stays when this fails."""
        from playwright.async_api import async_playwright

        playwright = await async_playwright().start()
        try:
            browser = await playwright.chromium.connect_over_cdp(self.handle.cdp_url)
            page = browser.contexts[0].pages[0]
            brake = await self._joined(page)
            guard = PersonGuard(NavigationGuard(NavigationPolicy(allow_private=False)))
            await guard.install(page)
        except BaseException:
            await playwright.stop()
            raise
        await self._swap(page, brake, (playwright, guard))
        return page

    async def stop(self) -> None:
        """Stop what the page is loading and running."""
        if self._brake is not None:
            await self._brake.stop()

    async def empty(self) -> None:
        """Leave the page for a blank one, over the connection there is: one that hangs lets no new one in."""
        from playwright.async_api import Error

        if self.page is not None:
            with contextlib.suppress(Error, TimeoutError):
                async with asyncio.timeout(EMPTY_SECONDS):
                    await self.page.goto(BLANK_PAGE)

    async def release(self) -> None:
        """End the connection and the browser."""
        try:
            await self._swap()
        finally:
            await self.handle.release()

    async def _swap(
        self, page: Page | None = None, brake: Brake | None = None, person: tuple[Playwright, PersonGuard] | None = None
    ) -> None:
        """End the connection there is, for the one given."""
        before = self._person
        self.page, self._brake, self._person = page, brake, person
        if before is not None:
            playwright, guard = before
            await guard.finish()
            await playwright.stop()
        await self.handle.disconnect()

    async def _joined(self, page: Page) -> Brake:
        def lost(_page: Page) -> None:
            if self.page is page:  # not a connection this ended itself
                self._lost()

        page.on("crash", lost)
        page.on("close", lost)
        brake = Brake(page)
        await brake.install()
        return brake
