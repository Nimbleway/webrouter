"""A page that navigates while its snapshot is being compacted, on a thread, by the async handle."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from web_router.exceptions import StaleElementError
from web_router.providers import _page
from web_router.providers._page import AsyncPage


def _open() -> tuple[AsyncPage, SimpleNamespace]:
    async def aria_snapshot(**_: Any) -> str:
        return '- button "Pay" [ref=e5]'

    async def title() -> str:
        return str(browser.url)

    browser = SimpleNamespace(url="https://old.example/", aria_snapshot=aria_snapshot, title=title)
    page = AsyncPage("steel", "s", "ws://x")
    page._page = browser  # type: ignore[assignment]
    return page, browser


async def test_two_snapshots_at_once_keep_their_refs() -> None:
    page, _ = _open()

    await asyncio.gather(*(page.snapshot(max_chars=None, timeout=5) for _ in range(2)))

    page._in_snapshot("click", "e5")


async def test_a_snapshot_keeps_its_own_address_and_title_and_loses_its_refs(monkeypatch: pytest.MonkeyPatch) -> None:
    page, browser = _open()
    loop, compact = asyncio.get_running_loop(), _page.compact_snapshot

    async def navigate() -> None:
        browser.url = "https://new.example/"
        page._on_navigated(SimpleNamespace(parent_frame=None))  # type: ignore[arg-type]
        page._refs = frozenset({"e9"})  # as a snapshot of the new page leaves them

    def while_navigating(tree: str) -> str:
        asyncio.run_coroutine_threadsafe(navigate(), loop).result(5)
        return compact(tree)

    monkeypatch.setattr(_page, "compact_snapshot", while_navigating)
    taken = await page.snapshot(max_chars=None, timeout=5)

    assert taken.url == taken.title == "https://old.example/" and "e5" in taken.tree
    with pytest.raises(StaleElementError):
        await page.click(ref="e5", selector=None, timeout=5)
    page._in_snapshot("click", "e9")
