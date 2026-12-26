"""What a person typed while they had the page, and how it is kept from what the agent reads."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import re
from collections.abc import AsyncIterator, Awaitable, Iterable
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel

from web_router.constants_snapshot import BROWSER_HIDDEN_VALUE
from web_router.exceptions import BrowserActionError
from web_router_gateway.browser_worker.constants import STOP_SECONDS
from web_router_gateway.browser_worker.constants_typed import (
    COVER_JS,
    LEAST_TYPED_CHARS,
    LONGEST_TYPED_LINE,
    MOST_TYPED_FIELDS,
    TOLD,
    UNCOVER_JS,
    UNWATCH_JS,
    WATCH_JS,
)

if TYPE_CHECKING:
    from playwright.async_api import Page


class Typed:
    """Remembers what was typed until the session ends, in this process only."""

    def __init__(self) -> None:
        self._texts: dict[str, str] = {}
        self._watches = 0

    @property
    def watched(self) -> bool:
        """Whether a person has had the page."""
        return self._watches > 0

    async def watch(self, page: Page) -> None:
        """Take note of what is typed from now on, in ``page`` and every other tab of its browser."""
        self._watches += 1
        told = f"{TOLD}{self._watches}"
        await page.context.expose_binding(told, lambda _source, field: self._note([field]))
        await page.context.add_init_script(f"({WATCH_JS})({told!r})")
        self._note(await _in_every_frame(page.context.pages, WATCH_JS, told))

    async def unwatch(self, page: Page) -> None:
        """Stop, once what the fields last held is known. A page that does not answer told it as it was typed."""
        with contextlib.suppress(TimeoutError):
            async with asyncio.timeout(STOP_SECONDS):
                self._note(await _in_every_frame(page.context.pages, UNWATCH_JS))

    @contextlib.asynccontextmanager
    async def covered(self, page: Page) -> AsyncIterator[None]:
        """Draw the fields a person typed in without their text."""
        try:
            await _in_every_frame([page], COVER_JS)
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
            exc.detail = self.hide(exc.detail)
            raise
        return result.model_copy(update={name: self.hide(text) for name, text in result if isinstance(text, str)})

    def hide(self, text: str) -> str:
        """``text`` without what a person typed, also as an address or HTML writes it."""
        lines = {line.strip() for typed in self._texts.values() for line in typed.splitlines()}
        pieces = {
            line[at : at + LONGEST_TYPED_LINE]
            for line in lines
            if len(line) >= LEAST_TYPED_CHARS
            for at in range(0, len(line), LONGEST_TYPED_LINE)
        }
        return _pattern(frozenset(pieces)).sub(BROWSER_HIDDEN_VALUE, text) if pieces else text

    def _note(self, fields: Iterable[Any]) -> None:
        for field, text in fields:
            if text and (field in self._texts or len(self._texts) < MOST_TYPED_FIELDS):
                self._texts[field] = text


async def _in_every_frame(pages: Iterable[Page], script: str, argument: str | None = None) -> list[Any]:
    """What ``script`` returned in each frame, in one list."""
    from playwright.async_api import Error

    async def run(frame: Any) -> list[Any]:
        with contextlib.suppress(Error):  # it is gone, and what was typed in it was told as it was typed
            return await frame.evaluate(script, argument) or []
        return []

    answers = await asyncio.gather(*(run(frame) for page in pages for frame in page.frames))
    return [one for answer in answers for one in answer]


@functools.lru_cache(maxsize=1)
def _pattern(pieces: frozenset[str]) -> re.Pattern[str]:
    longest_first = sorted(pieces, key=len, reverse=True)
    return re.compile("|".join("".join(map(_written, piece)) for piece in longest_first), re.IGNORECASE)


@functools.cache
def _written(char: str) -> str:
    """Every way a page, an address, HTML or a snapshot may write ``char``."""
    if char.isspace():
        return r"(?:\s|\+|%(?:25)*20|&nbsp;)+"
    named = {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': '&quot;|\\\\"', "'": "&apos;|''", "\\": r"\\\\"}
    quoted = "".join(f"%(?:25)*{byte:02x}" for byte in char.encode())
    ways = [*([named[char]] if char in named else []), quoted, f"&#0*{ord(char)};|&#x0*{ord(char):x};", re.escape(char)]
    return f"(?:{'|'.join(ways)})"
