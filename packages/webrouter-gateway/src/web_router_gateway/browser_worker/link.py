"""The one connection a worker has to its page: the agent's, or a person's, and never both."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from typing import TYPE_CHECKING

from pydantic import BaseModel

from web_router.exceptions import BrowserActionError
from web_router.mcp.navigation import NavigationGuard, NavigationPolicy
from web_router.providers.base import AsyncBrowserHandle
from web_router_gateway.browser_worker.actions import Action, Snapshot, TakeScreenshot
from web_router_gateway.browser_worker.constants import (
    BLANK_PAGE,
    CDP_TARGET,
    EMPTY_SECONDS,
    MSG_PAGE_GONE,
    TAKEOVER_SECONDS,
)
from web_router_gateway.browser_worker.person import PersonGuard
from web_router_gateway.browser_worker.quiet import Brake, close_if_stuck
from web_router_gateway.browser_worker.refusals import hide_refusals
from web_router_gateway.browser_worker.typed import Typed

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
        self.typed = Typed()
        self.page: Page | None = None
        self._target: str | None = None
        self._brake: Brake | None = None
        self._lost = lost
        self._person: tuple[Playwright, PersonGuard] | None = None

    @property
    def cut(self) -> bool:
        """Whether the page was driven before, and no connection to it is left."""
        return self._target is not None and self.page is None

    async def connect(self) -> None:
        """Connect the agent, under a guard of its own.

        Raises:
            BrowserActionError: if the page cannot be driven.
        """
        self.guard = guard = NavigationGuard(NavigationPolicy(allow_private=False))

        async def connected(first: Page) -> Page:
            page = await self._driven(first)
            brake = await self._joined(page)
            hide_refusals(page, guard)
            await guard.install(page)
            self.page, self._brake = page, brake
            return page

        self.handle.on_connect(connected)
        await self.handle.read()  # any action connects. A snapshot would give out refs the agent has not seen

    async def to_agent(self) -> None:
        """Connect the agent in place of whoever is connected. Its refs from before are gone."""
        await self._close_stuck()
        if self.typed.watched and self.page is not None:
            await self.typed.unwatch(self.page)
        await self._swap()
        with contextlib.suppress(BrowserActionError, TimeoutError):  # its next action connects, or says why it cannot
            async with asyncio.timeout(TAKEOVER_SECONDS):
                await self.connect()

    async def to_person(self) -> Page:
        """Connect a person in place of whoever is connected, who stays when that one cannot connect."""
        from playwright.async_api import async_playwright

        await self._close_stuck()
        playwright = await async_playwright().start()
        try:
            browser = await playwright.chromium.connect_over_cdp(self.handle.cdp_url)
            page = await self._driven(browser.contexts[0].pages[0])
            brake = await self._joined(page)
            guard = PersonGuard(NavigationGuard(NavigationPolicy(allow_private=False)))
            await guard.install(page)
            await self.typed.watch(page)
        except BaseException:
            await playwright.stop()
            raise
        await self._swap(page, brake, (playwright, guard))
        return page

    async def run(self, name: str, action: Action) -> BaseModel:
        """Run the agent's action ``name``. One that shows the page's fields shows none a person typed in."""
        page = self.page

        async def act() -> BaseModel:
            result: BaseModel = await getattr(self.handle, name)(**dict(action))
            return result

        async def picture() -> BaseModel:
            assert page is not None
            async with self.typed.covered(page):
                return await act()

        if page is None or not self.typed.watched or not isinstance(action, Snapshot | TakeScreenshot):
            return await act()
        return await self.typed.showing(page, picture if isinstance(action, TakeScreenshot) else act)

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

    async def _close_stuck(self) -> None:
        """Close every other page that does not answer: a new connection would wait for it."""
        if self.page is not None:
            await asyncio.gather(*(close_if_stuck(page) for page in self.page.context.pages if page is not self.page))

    async def _driven(self, first: Page) -> Page:
        """The page the session drives: the one it began on, which a new connection need not list first."""
        if self._target is None:
            self._target = await _target_of(first)
            return first
        for page in first.context.pages:
            if await _target_of(page) == self._target:
                return page
        self._lost()
        raise LookupError(MSG_PAGE_GONE)

    async def _joined(self, page: Page) -> Brake:
        def lost(_page: Page) -> None:
            if self.page is page:  # not a connection this ended itself
                self._lost()

        page.on("crash", lost)
        page.on("close", lost)
        brake = Brake(page)
        await brake.install()
        return brake


async def _target_of(page: Page) -> str:
    """What the browser itself calls ``page``, on every connection."""
    session = await page.context.new_cdp_session(page)
    answer = await session.send(CDP_TARGET)
    await session.detach()
    return str(answer["targetInfo"]["targetId"])
