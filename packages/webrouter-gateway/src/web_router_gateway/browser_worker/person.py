"""Keeps the tabs a person drives on addresses it may open, without taking a page they finished away from them."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

from web_router.mcp.navigation import NavigationGuard
from web_router_gateway.browser_worker.constants import (
    BLANK_PAGE,
    BLANKING_SECONDS,
    PROXY_ERROR_HEADER,
    PROXY_REFUSED_STATUS,
)

if TYPE_CHECKING:
    from playwright.async_api import Frame, Page, Response


class PersonGuard:
    """Empties a frame that reached a refused address, and only that frame.

    The agent's guard looks after each action, and one refused request then costs the agent its page. A person takes
    no actions it could look after, and a login often makes a request that is refused, so their page stays.
    """

    def __init__(self, guard: NavigationGuard) -> None:
        self._guard = guard
        self._blanking: set[asyncio.Task[None]] = set()

    async def install(self, page: Page) -> None:
        page.context.on("page", self._watch)
        await self._guard.install(page)
        for tab in page.context.pages:
            self._watch(tab)

    async def finish(self) -> None:
        """Wait for the frames still being emptied."""
        if self._blanking:
            await asyncio.wait(self._blanking, timeout=BLANKING_SECONDS)

    def _watch(self, tab: Page) -> None:
        tab.on("framenavigated", self._navigated)
        tab.on("response", self._answered)
        for frame in tab.frames:
            self._navigated(frame)

    def _navigated(self, frame: Frame) -> None:
        if self._guard.policy.refusal(frame.url, current=True, frame=frame.parent_frame is not None) is not None:
            self._blank(frame)

    def _answered(self, response: Response) -> None:
        """Empty a frame that shows the proxy's own refusal in place of a page."""
        refused = response.status == PROXY_REFUSED_STATUS and PROXY_ERROR_HEADER in response.headers
        if refused and response.request.is_navigation_request():
            self._blank(response.request.frame)

    def _blank(self, frame: Frame) -> None:
        task = asyncio.create_task(_blank(frame))
        self._blanking.add(task)
        task.add_done_callback(self._blanking.discard)


async def _blank(frame: Frame) -> None:
    from playwright.async_api import Error

    with contextlib.suppress(Error):  # it left by itself, or the page is gone
        await frame.goto(BLANK_PAGE)
