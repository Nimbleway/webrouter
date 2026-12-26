"""What a person typed while they had the page, and how it is kept from what the agent reads."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable
from typing import TYPE_CHECKING, Any, TypeVar
from uuid import uuid4

from pydantic import BaseModel

from web_router.exceptions import BrowserActionError
from web_router_gateway.browser_worker.constants import STOP_SECONDS
from web_router_gateway.browser_worker.constants_typed import (
    COVER_JS,
    LONGEST_FIELD_ID,
    MARK_JS,
    MARK_SECONDS,
    OWN_TEXTS_JS,
    SHOWN_JS,
    TEXTS_JS,
    TOLD,
    UNCOVER_JS,
    UNMARKED_JS,
    UNWATCH_JS,
    WATCH_JS,
)
from web_router_gateway.browser_worker.texts import Texts

if TYPE_CHECKING:
    from playwright.async_api import Frame, Page

_Shown = TypeVar("_Shown")


class Typed:
    """Takes note of what a person types, and masks it for the agent until the session ends."""

    def __init__(self) -> None:
        self.texts = Texts()
        self.watched = False
        """Whether a person has had the page, or nearly."""

    async def watch(self, page: Page) -> None:
        """Take note of what is typed from now on, in ``page`` and every other tab of its browser."""
        self.watched = True
        await page.context.expose_binding(TOLD, lambda _source, field: self._note([field]))
        await page.context.add_init_script(f"({WATCH_JS})({TOLD!r})")
        await _in_every_frame(page.context.pages, WATCH_JS, TOLD)

    async def unwatch(self, page: Page) -> None:
        """Stop, once what the fields last held is known. A page that does not answer told it as it was typed."""
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(STOP_SECONDS):
                self._note(await _in_every_frame(page.context.pages, UNWATCH_JS))

    def answered(self, text: str) -> None:
        """Take note of ``text``, which a person gave as the answer to a page's question."""
        self.texts.note(uuid4().hex, text)

    async def showing(self, page: Page, show: Callable[[], Awaitable[_Shown]]) -> _Shown:
        """What ``show`` returns, once no field it may show lacks its mark.

        They are marked before, as the page can be gone or busy after, and again after, as it can be busy before.
        """
        await self.mark(page)
        while True:
            shown = await show()
            if not await self.mark(page):
                return shown

    async def mark(self, page: Page) -> bool:
        """Mark each field that holds what a person typed and has no mark, and say whether there was one.

        The page never learns what is looked for.
        """
        return any(await asyncio.gather(*(self._mark(frame) for frame in _loaded([page]))))

    @contextlib.asynccontextmanager
    async def covered(self, page: Page) -> AsyncIterator[None]:
        """Leave the fields a person typed in, and what repeats their text, out of the picture."""
        try:
            await asyncio.gather(*(self._cover(frame) for frame in _loaded([page])))
            yield
        finally:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(STOP_SECONDS):
                    await _in_every_frame([page], UNCOVER_JS)

    async def hiding(self, action: Awaitable[BaseModel]) -> BaseModel:
        """What ``action`` returns or fails with, without what a person typed."""
        try:
            result = await action
        except BrowserActionError as exc:
            exc.detail = self.texts.hide(exc.detail)
            raise
        return result.model_copy(update={name: self.texts.hide(text) for name, text in result if isinstance(text, str)})

    async def _mark(self, frame: Frame) -> bool:
        from playwright.async_api import Error

        known: list[int] = []
        with contextlib.suppress(Error, TimeoutError):  # it is gone, and its fields with it, or does not answer
            async with asyncio.timeout(MARK_SECONDS):
                fields = await frame.evaluate_handle(UNMARKED_JS)
                known = [at for at, text in enumerate(await fields.evaluate(TEXTS_JS)) if self.texts.holds(text)]
                if known:
                    await fields.evaluate(MARK_JS, known)
                await fields.dispose()  # the page would keep every field it has since removed
        return bool(known)

    async def _cover(self, frame: Frame) -> None:
        from playwright.async_api import Error

        with contextlib.suppress(Error):  # it is gone
            shown = await frame.evaluate_handle(SHOWN_JS)
            texts = await shown.evaluate(OWN_TEXTS_JS)
            await shown.evaluate(COVER_JS, [at for at, text in enumerate(texts) if self.texts.hide(text) != text])
            await shown.dispose()

    def _note(self, fields: Iterable[Any]) -> None:
        """Remember each ``[field, text]`` a page told. A page can call the worker too, with anything."""
        for one in fields:
            match one:
                case [str(field), str(text)]:
                    self.texts.note(field[:LONGEST_FIELD_ID], text)


def _loaded(pages: Iterable[Page]) -> list[Frame]:
    """Every frame but those the page has yet to load, as one far below: they hold nothing, and do not answer."""
    return [frame for page in pages for frame in page.frames if frame.url]


async def _in_every_frame(pages: Iterable[Page], script: str, argument: str | None = None) -> list[Any]:
    """What ``script`` returned in each frame, in one list."""
    from playwright.async_api import Error

    async def run(frame: Frame) -> list[Any]:
        with contextlib.suppress(Error):  # it is gone, and what was typed in it was told as it was typed
            return await frame.evaluate(script, argument) or []
        return []

    answers = await asyncio.gather(*(run(frame) for frame in _loaded(pages)))
    return [one for answer in answers for one in answer]
