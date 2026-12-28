"""What happens on a page while a snapshot asks it what its fields hold."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest

from web_router.exceptions import BrowserActionError, StaleElementError
from web_router.providers._page import AsyncPage, SyncPage
from web_router.types_page import PageSnapshot

FIRST = '- button "Pay" [ref=e5]'
SECOND = '- button "Confirm" [ref=e6]'


class _Browser:
    """A page that shows ``FIRST``, and answers the first question about its fields only once ``answer`` is set."""

    def __init__(self) -> None:
        self.url, self.tree, self.has_title = "https://old.example/", FIRST, True
        self.asked, self.answer = asyncio.Event(), asyncio.Event()

    async def title(self) -> str:
        if not self.has_title:
            raise RuntimeError("no title")
        return self.url

    async def aria_snapshot(self, **_: Any) -> str:
        return self.tree

    def locator(self, _: str) -> Any:
        return SimpleNamespace(evaluate=self._fields)

    async def _fields(self, *_: Any, **__: Any) -> list[Any]:
        if not self.asked.is_set():
            self.asked.set()
            await self.answer.wait()
        return []


def _open() -> tuple[AsyncPage, _Browser]:
    page, browser = AsyncPage("steel", "s", "ws://x"), _Browser()
    page._page = browser  # type: ignore[assignment]
    return page, browser


async def _late(page: AsyncPage, browser: _Browser, meanwhile: Callable[[], Awaitable[None]]) -> PageSnapshot:
    """The answer of a snapshot of ``FIRST``, with ``meanwhile`` run while the page is asked about its fields."""
    late = asyncio.create_task(page.snapshot(max_chars=None, timeout=5))
    await asyncio.wait_for(browser.asked.wait(), 5)
    await meanwhile()
    browser.answer.set()
    return await late


def _usable(page: AsyncPage | SyncPage, *refs: str) -> None:
    for ref in ("e5", "e6"):
        with contextlib.nullcontext() if ref in refs else pytest.raises(StaleElementError):
            page._in_snapshot("click", ref)


@pytest.mark.parametrize("snapshot_after", [False, True])
async def test_a_snapshot_the_page_left_keeps_its_address_and_title_and_loses_its_refs(snapshot_after: bool) -> None:
    page, browser = _open()

    async def navigate() -> None:
        browser.url, browser.tree = "https://new.example/", SECOND
        page._on_navigated(SimpleNamespace(parent_frame=None))  # type: ignore[arg-type]
        if snapshot_after:
            await page.snapshot(max_chars=None, timeout=5)

    taken = await _late(page, browser, navigate)

    assert taken.url == taken.title == "https://old.example/" and "e5" in taken.tree
    _usable(page, *["e6"] * snapshot_after)


def test_a_sync_snapshot_the_page_left_keeps_its_address_and_title_and_loses_its_refs() -> None:
    page, browser = SyncPage("steel", "s", "ws://x"), SimpleNamespace(url="https://old.example/")

    def navigate(*_: Any, **__: Any) -> list[Any]:
        browser.url = "https://new.example/"
        page._on_navigated(SimpleNamespace(parent_frame=None))  # type: ignore[arg-type]
        return []

    browser.title, browser.aria_snapshot = lambda: browser.url, lambda **_: FIRST
    browser.locator = lambda _: SimpleNamespace(evaluate=navigate)
    page._page = browser  # type: ignore[assignment]

    taken = page.snapshot(max_chars=None, timeout=5)

    assert browser.url == "https://new.example/"
    assert taken.url == taken.title == "https://old.example/" and "e5" in taken.tree
    _usable(page)

    browser.locator = lambda _: SimpleNamespace(evaluate=lambda *_, **__: [])  # the page stays from here on
    page.snapshot(max_chars=None, timeout=5)
    _usable(page, "e5")


async def test_a_snapshot_that_finishes_after_a_newer_one_leaves_the_newer_refs() -> None:
    page, browser = _open()

    async def newer() -> None:
        browser.tree = SECOND
        await page.snapshot(max_chars=None, timeout=5)

    assert "e5" in (await _late(page, browser, newer)).tree
    _usable(page, "e6")


async def test_a_newer_snapshot_that_fails_leaves_the_older_one_its_refs() -> None:
    page, browser = _open()

    async def newer() -> None:
        browser.tree, browser.has_title = SECOND, False
        with pytest.raises(BrowserActionError):
            await page.snapshot(max_chars=None, timeout=5)

    await _late(page, browser, newer)
    _usable(page, "e5")
