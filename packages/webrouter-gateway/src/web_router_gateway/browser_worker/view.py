"""A live view: the page's picture on its way to a person, and what they do on its way to the page."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, Protocol

from web_router_gateway.body import readable
from web_router_gateway.browser_worker.constants import STOP_SECONDS
from web_router_gateway.browser_worker.inputs import perform

if TYPE_CHECKING:
    from playwright.async_api import CDPSession, Page

PICTURE = {"format": "jpeg", "quality": 70, "maxWidth": 1920, "maxHeight": 1200}


class Viewer(Protocol):
    """The person's end of the connection. Starlette's ``WebSocket`` is one."""

    async def send_bytes(self, data: bytes) -> None: ...
    async def send_text(self, data: str) -> None: ...
    def iter_text(self) -> AsyncIterator[str]: ...


async def show(page: Page, viewer: Viewer) -> None:
    """Send the picture of ``page`` each time it changes, and do to the page what comes back, until ``viewer`` leaves.

    Before a picture whose page has another address or size, a text says so: ``{"url", "width", "height"}``. The size
    is in the page's own pixels, which are what a mouse's position counts in.
    """
    cdp = await page.context.new_cdp_session(page)
    pictures: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
    cdp.on("Page.screencastFrame", pictures.put_nowait)

    def moved(_frame: object) -> None:
        pictures.put_nowait(None)  # a page can change its address and not its picture

    page.on("framenavigated", moved)
    showing = asyncio.create_task(_send(page, viewer, cdp, pictures))
    doing = asyncio.create_task(_do(viewer, cdp))
    try:
        await cdp.send("Page.startScreencast", PICTURE)
        done, _ = await asyncio.wait([showing, doing], return_when=asyncio.FIRST_COMPLETED)
        for one in done:
            one.result()
    finally:
        page.remove_listener("framenavigated", moved)
        await _stop(cdp, showing, doing)


async def _send(page: Page, viewer: Viewer, cdp: CDPSession, pictures: asyncio.Queue[dict[str, Any] | None]) -> None:
    size, told = (0, 0), ""
    while True:
        picture = await pictures.get()
        if picture is not None:
            size = (picture["metadata"]["deviceWidth"], picture["metadata"]["deviceHeight"])
        stands = json.dumps({"url": readable(page.url), "width": size[0], "height": size[1]})
        if stands != told and all(size):
            await viewer.send_text(told := stands)
        if picture is not None:
            await viewer.send_bytes(base64.b64decode(picture["data"]))
            # Only now, so a slow viewer gets fewer pictures and not later ones.
            await cdp.send("Page.screencastFrameAck", {"sessionId": picture["sessionId"]})


async def _do(viewer: Viewer, cdp: CDPSession) -> None:
    async for message in viewer.iter_text():
        await perform(cdp, message)


async def _stop(cdp: CDPSession, *tasks: asyncio.Task[None]) -> None:
    from playwright.async_api import Error

    for task in tasks:
        task.cancel()
    await asyncio.wait(tasks)
    with contextlib.suppress(Error, TimeoutError):  # a page that hangs never answers
        async with asyncio.timeout(STOP_SECONDS):
            await cdp.send("Page.stopScreencast")
            await cdp.detach()
