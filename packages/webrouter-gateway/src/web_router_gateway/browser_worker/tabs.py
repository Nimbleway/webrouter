"""The tabs a page opens beside its own."""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from web_router.mcp.navigation import NavigationPolicy

if TYPE_CHECKING:
    from playwright.async_api import Page


def close_refused_tabs(page: Page, policy: NavigationPolicy) -> None:
    """From now on, close a tab that ``page`` opens once it is at an address ``policy`` refuses.

    As in a frame, only the network address and ``file:`` count: a page may show its own ``blob:`` in a new tab.
    """

    async def watch(tab: Page) -> None:
        async def check(_moved: object = None) -> None:
            if policy.refusal(tab.url, current=True, frame=True) is not None:
                with contextlib.suppress(Exception):  # it closed by itself, or the browser is gone
                    await tab.close()

        tab.on("framenavigated", check)
        await check()  # it is announced once it has an address

    page.context.on("page", watch)
