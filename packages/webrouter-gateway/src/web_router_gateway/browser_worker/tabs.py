"""The tabs a page opens beside its own."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from web_router.mcp.navigation import NavigationPolicy
from web_router_gateway.browser_worker.constants import LOG_TAB_NOT_CLOSED, WORKER_PROG

if TYPE_CHECKING:
    from playwright.async_api import Page

_LOG = logging.getLogger(WORKER_PROG)


def close_refused_tabs(page: Page, policy: NavigationPolicy) -> None:
    """From now on, close a tab that ``page`` opens once it is at an address ``policy`` refuses.

    As in a frame, only the network address and ``file:`` count: a page may show its own ``blob:`` in a new tab.
    """

    async def watch(tab: Page) -> None:
        async def check(_moved: object = None) -> None:
            if policy.refusal(tab.url, frame=True) is None:
                return
            try:
                await tab.close()
            except Exception as exc:
                if not tab.is_closed():  # as it is once it closed by itself, or the browser is gone
                    _LOG.warning(LOG_TAB_NOT_CLOSED, type(exc).__name__)

        tab.on("framenavigated", check)
        await check()  # it is announced once it has an address

    page.context.on("page", watch)
