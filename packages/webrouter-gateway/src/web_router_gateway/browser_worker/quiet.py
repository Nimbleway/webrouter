"""Finds out whether a page still has something to do, and makes it stop."""

from __future__ import annotations

import asyncio
import contextlib
from typing import TYPE_CHECKING

from web_router_gateway.browser_worker.constants import (
    CDP_EVALUATE,
    CDP_STOP_LOADING,
    CDP_STOP_SCRIPTS,
    IDLE_ROUNDS,
    IDLE_SECONDS,
    STOP_SECONDS,
)

if TYPE_CHECKING:
    from playwright.async_api import CDPSession, Frame, Page


async def idle(page: Page) -> None:
    """Wait until every process that draws the page has done what was queued for it. One may never do so.

    Asked from outside, not by a timer in each frame: a frame that may not run scripts, or has yet to load, has none.
    """
    await asyncio.gather(_answers(page, page), *(_frame_answers(page, frame) for frame in page.frames[1:]))


async def _answers(page: Page, target: Page | Frame) -> None:
    session = await page.context.new_cdp_session(target)
    for _ in range(IDLE_ROUNDS):  # input held back while a script ran is queued only once that script is over
        await session.send(CDP_EVALUATE, {"expression": "0"})
        await asyncio.sleep(IDLE_SECONDS)
    await session.detach()  # not when cut short: Playwright holds this back for as long as the page does not answer


async def close_if_stuck(page: Page) -> None:
    """Close a page that does not answer in time."""
    from playwright.async_api import Error

    with contextlib.suppress(Error, TimeoutError):  # it is gone, or cannot be closed either
        try:
            async with asyncio.timeout(STOP_SECONDS):
                await idle(page)
        except TimeoutError:
            async with asyncio.timeout(STOP_SECONDS):
                await page.close()


async def _frame_answers(page: Page, frame: Frame) -> None:
    from playwright.async_api import Error

    with contextlib.suppress(Error):  # it is gone, or is drawn by the page's own process
        await _answers(page, frame)


class Brake:
    """Stops a page while a script of it, or of a frame from another site, still runs.

    It takes a session opened before that script began: one opened later is answered only when the script is over.
    """

    def __init__(self, page: Page) -> None:
        self._page = page
        self._sessions: dict[Page | Frame, CDPSession] = {}
        self._opening: set[asyncio.Task[None]] = set()

    async def install(self) -> None:
        self._page.on("framenavigated", self._navigated)
        self._page.on("framedetached", self._detached)
        for frame in self._page.frames[1:]:
            self._navigated(frame)  # not awaited: one that is busy now would hold up whoever connects
        await self._open(self._page)

    async def stop(self) -> None:
        """Stop the page's loading and every script that runs in it."""
        sends = [self._send(session, CDP_STOP_SCRIPTS) for session in self._sessions.values()]
        if page := self._sessions.get(self._page):
            sends.append(self._send(page, CDP_STOP_LOADING))
        await asyncio.gather(*sends)

    def _detached(self, frame: Frame) -> None:
        self._sessions.pop(frame, None)

    def _navigated(self, frame: Frame) -> None:
        if frame.parent_frame is not None:  # the page's own session outlives its navigations
            task = asyncio.create_task(self._follow(frame))
            self._opening.add(task)
            task.add_done_callback(self._opening.discard)

    async def _follow(self, frame: Frame) -> None:
        await self._open(frame)
        if frame.is_detached():  # meanwhile
            self._detached(frame)

    async def _open(self, target: Page | Frame) -> None:
        from playwright.async_api import Error

        with contextlib.suppress(Error):  # it is gone, or is drawn by the page's own process
            session = await self._page.context.new_cdp_session(target)
            before, self._sessions[target] = self._sessions.get(target), session
            if before is not None:
                await before.detach()

    async def _send(self, session: CDPSession, command: str) -> None:
        from playwright.async_api import Error

        with contextlib.suppress(Error, TimeoutError):
            async with asyncio.timeout(STOP_SECONDS):
                await session.send(command)
