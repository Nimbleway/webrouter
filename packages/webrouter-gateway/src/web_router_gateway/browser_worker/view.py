"""A live view: the picture of the tab in front on its way to a person, and what they do on its way to the tab."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
from typing import TYPE_CHECKING, Any

from starlette.websockets import WebSocket, WebSocketDisconnect

from web_router_gateway.browser_worker.constants import INPUT_SECONDS, STOP_SECONDS
from web_router_gateway.browser_worker.dialogs import Dialogs
from web_router_gateway.browser_worker.inputs import Answer, CloseTab, read
from web_router_gateway.browser_worker.typed import Typed

if TYPE_CHECKING:
    from playwright.async_api import CDPSession, Page

PICTURE = {"format": "jpeg", "quality": 70, "maxWidth": 1920, "maxHeight": 1200}


async def show(page: Page, viewer: WebSocket, typed: Typed) -> None:
    """Send the picture of the tab in front each time it changes, and do to it what comes back, until ``viewer`` leaves.

    The tab opened last is in front, and the one before it once that one closes. ``page`` is the session's own, which
    a person cannot close.

    Before a picture that another address, size, number of tabs or dialog goes with, a text tells them: ``{"url",
    "width", "height", "tabs", "tab", "dialog"}``. The size is in the tab's own pixels, which a mouse's position counts
    in, and 0 until the tab's first picture. ``tab`` is another number each time another tab is shown, and what the
    person does names the one they saw. ``typed`` takes note of what the person answers to a dialog.
    """
    await _View(page, viewer, typed).run()


class _View:
    def __init__(self, page: Page, viewer: WebSocket, typed: Typed) -> None:
        self._own, self._viewer, self._typed = page, viewer, typed
        self._front: Page | None = None
        self._cdp: CDPSession | None = None
        self._tab, self._size = 0, (0, 0)
        self._pictures: asyncio.Queue[tuple[CDPSession, dict[str, Any]] | None] = asyncio.Queue()
        """Each picture with the connection it came over, and ``None`` for any other change."""
        self._tabs = asyncio.Event()
        self._dialogs = Dialogs(self._changed)
        self._doing: set[asyncio.Task[None]] = set()

    async def run(self) -> None:
        context = self._own.context
        context.on("page", self._joined)
        context.on("dialog", self._dialogs.opened)
        for page in context.pages:
            self._joined(page)
        sending, doing, _ = tasks = [asyncio.create_task(way) for way in (self._send(), self._do(), self._follow())]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            if sending in done and isinstance(sending.exception(), WebSocketDisconnect):
                await doing  # what they sent before they left
            for one in done:
                one.result()
        finally:
            context.remove_listener("page", self._joined)
            context.remove_listener("dialog", self._dialogs.opened)
            for page in context.pages:
                page.remove_listener("close", self._closed)
                page.remove_listener("framenavigated", self._changed)
            for task in [*tasks, *self._doing]:
                task.cancel()
            await asyncio.wait(tasks)
            await self._dialogs.dismiss()
            await _end(self._cdp)

    def _joined(self, page: Page) -> None:
        page.on("close", self._closed)
        page.on("framenavigated", self._changed)  # a page can change its address and not its picture
        self._tabs.set()

    def _closed(self, page: Page) -> None:
        self._dialogs.forget(page)
        self._tabs.set()

    def _changed(self, _what: object = None) -> None:
        self._pictures.put_nowait(None)

    async def _follow(self) -> None:
        """Show the tab in front, whichever that is by now."""
        from playwright.async_api import Error

        while True:
            self._tabs.clear()
            # The own page need not be the first: a new connection lists the tabs in an order of its own.
            others = [page for page in self._own.context.pages if page is not self._own]
            front, shown = (others or [self._own])[-1], self._front
            before = self._cdp
            if front is not shown:
                self._cdp, self._front, self._size = None, front, (0, 0)
                self._tab += 1
            self._changed()  # only now, so no address goes with another tab
            if front is not shown:
                await _end(before)
                try:
                    await self._turn_to(front)
                except Error:
                    if front is self._own or not front.is_closed():
                        raise
            await self._tabs.wait()

    async def _turn_to(self, page: Page) -> None:
        self._cdp = cdp = await page.context.new_cdp_session(page)
        cdp.on("Page.screencastFrame", lambda picture: self._pictures.put_nowait((cdp, picture)))
        await cdp.send("Page.bringToFront")
        await cdp.send("Page.startScreencast", PICTURE)

    async def _send(self) -> None:
        told = ""
        while True:
            came = await self._pictures.get()
            if came is not None and came[0] is not self._cdp:
                continue  # of a tab no longer in front
            if came is not None:
                size = came[1]["metadata"]
                self._size = (size["deviceWidth"], size["deviceHeight"])
            stands = self._stands()
            if stands != told:
                await self._viewer.send_text(told := stands)
            if came is not None:
                await self._viewer.send_bytes(base64.b64decode(came[1]["data"]))
                await self._received(*came)

    def _stands(self) -> str:
        width, height = self._size
        return json.dumps(
            {
                "url": self._front.url if self._front else "",
                "width": width,
                "height": height,
                "tabs": len(self._own.context.pages),
                "tab": self._tab,
                "dialog": self._dialogs.first,
            }
        )

    async def _received(self, cdp: CDPSession, picture: dict[str, Any]) -> None:
        """Ask for the next picture. Only now, so a slow viewer gets fewer pictures and not later ones."""
        from playwright.async_api import Error

        with contextlib.suppress(Error):  # its tab closed
            await cdp.send("Page.screencastFrameAck", {"sessionId": picture["sessionId"]})

    async def _do(self) -> None:
        # Not iter_text, which fails once a picture could not be sent, with messages still to come.
        while (message := await self._viewer.receive())["type"] == "websocket.receive":
            what = read(message.get("text") or "")
            if isinstance(what, Answer):
                await self._answer(what)
            elif what.tab != self._tab:
                continue  # the person had yet to see that another is in front
            elif isinstance(what, CloseTab):
                await self._close_front()
            elif self._cdp is not None and all(self._size) and not self._dialogs.first:  # else they cannot have seen it
                doing = asyncio.create_task(_perform(self._cdp, *what.call()))
                self._doing.add(doing)
                doing.add_done_callback(self._doing.discard)
                await asyncio.wait([doing], timeout=INPUT_SECONDS)

    async def _answer(self, answer: Answer) -> None:
        asked = self._dialogs.first
        if asked and asked["id"] == answer.id:
            if answer.accept and answer.text != asked["text"]:
                self._typed.answered(answer.text)
            await self._dialogs.answer(answer.accept, answer.text)

    async def _close_front(self) -> None:
        from playwright.async_api import Error

        if self._front is not None and self._front is not self._own:
            with contextlib.suppress(Error):  # it closed by itself
                await self._front.close()


async def _perform(cdp: CDPSession, method: str, given: dict[str, Any]) -> None:
    from playwright.async_api import Error

    with contextlib.suppress(Error):  # its tab closed, as many do at a click
        await cdp.send(method, given)


async def _end(cdp: CDPSession | None) -> None:
    from playwright.async_api import Error

    if cdp is not None:
        with contextlib.suppress(Error, TimeoutError):  # a page that hangs never answers
            async with asyncio.timeout(STOP_SECONDS):
                await cdp.send("Page.stopScreencast")
                await cdp.detach()
