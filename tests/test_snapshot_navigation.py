"""What happens on a page while its snapshot is being compacted, on a thread, by the async handle."""

from __future__ import annotations

import asyncio
import contextlib
import threading
from collections.abc import Awaitable, Callable
from types import SimpleNamespace
from typing import Any

import pytest

from web_router.exceptions import BrowserActionError, StaleElementError
from web_router.providers import _page
from web_router.providers._page import AsyncPage

FIRST = '- button "Pay" [ref=e5]'
SECOND = '- button "Confirm" [ref=e6]'


def _tree(text: str) -> Any:
    async def aria_snapshot(**_: Any) -> str:
        return text

    return aria_snapshot


def _open() -> tuple[AsyncPage, SimpleNamespace]:
    async def title() -> str:
        return str(browser.url)

    browser = SimpleNamespace(url="https://old.example/", aria_snapshot=_tree(FIRST), title=title)
    page = AsyncPage("steel", "s", "ws://x")
    page._page = browser  # type: ignore[assignment]
    return page, browser


async def test_two_snapshots_at_once_keep_their_refs() -> None:
    page, _ = _open()

    await asyncio.gather(*(page.snapshot(max_chars=None, timeout=5) for _ in range(2)))

    page._in_snapshot("click", "e5")


async def _late(monkeypatch: pytest.MonkeyPatch, page: AsyncPage, meanwhile: Callable[[], Awaitable[None]]) -> Any:
    """The answer of a snapshot of ``FIRST``, with ``meanwhile`` run between its tree being read and its end."""
    compact = _page.compact_snapshot
    read, go_on = threading.Event(), threading.Event()

    def slow_for_the_first(tree: str) -> str:
        if tree == FIRST:
            read.set()
            assert go_on.wait(5)
        return compact(tree)

    monkeypatch.setattr(_page, "compact_snapshot", slow_for_the_first)
    late = asyncio.create_task(page.snapshot(max_chars=None, timeout=5))
    assert await asyncio.to_thread(read.wait, 5)
    await meanwhile()
    go_on.set()
    return await late


def _usable(page: AsyncPage, *refs: str) -> None:
    for ref in ("e5", "e6"):
        with contextlib.nullcontext() if ref in refs else pytest.raises(StaleElementError):
            page._in_snapshot("click", ref)


@pytest.mark.parametrize("snapshot_after", [False, True])
async def test_a_snapshot_the_page_left_keeps_its_address_and_title_and_loses_its_refs(
    monkeypatch: pytest.MonkeyPatch, snapshot_after: bool
) -> None:
    page, browser = _open()

    async def navigate() -> None:
        browser.url, browser.aria_snapshot = "https://new.example/", _tree(SECOND)
        page._on_navigated(SimpleNamespace(parent_frame=None))  # type: ignore[arg-type]
        if snapshot_after:
            await page.snapshot(max_chars=None, timeout=5)

    taken = await _late(monkeypatch, page, navigate)

    assert taken.url == taken.title == "https://old.example/" and "e5" in taken.tree
    _usable(page, *["e6"] * snapshot_after)


async def test_a_snapshot_that_finishes_after_a_newer_one_leaves_the_newer_refs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    page, browser = _open()

    async def newer() -> None:
        browser.aria_snapshot = _tree(SECOND)
        await page.snapshot(max_chars=None, timeout=5)

    assert "e5" in (await _late(monkeypatch, page, newer)).tree
    _usable(page, "e6")


async def test_a_newer_snapshot_that_fails_leaves_the_older_one_its_refs(monkeypatch: pytest.MonkeyPatch) -> None:
    page, browser = _open()

    async def no_title() -> str:
        raise RuntimeError("no title")

    async def newer() -> None:
        browser.aria_snapshot, browser.title = _tree(SECOND), no_title
        with pytest.raises(BrowserActionError):
            await page.snapshot(max_chars=None, timeout=5)

    await _late(monkeypatch, page, newer)
    _usable(page, "e5")
