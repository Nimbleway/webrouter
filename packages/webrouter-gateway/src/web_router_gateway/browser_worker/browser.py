"""How a worker starts Chromium."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from web_router import AsyncWebRouter
from web_router.providers.base import AsyncBrowserHandle
from web_router_gateway.browser_worker.actions import OpenSession
from web_router_gateway.browser_worker.constants import FIXED_SWITCHES, PROVIDER_LOCAL, SWITCH_PROXY

OpenBrowser = Callable[[OpenSession], Awaitable[AsyncBrowserHandle]]


def browser_opener(proxy: str) -> OpenBrowser:
    """Starts this machine's Chromium, with every connection of its pages sent through ``proxy``."""
    router = AsyncWebRouter()
    switches = {SWITCH_PROXY: proxy, **FIXED_SWITCHES}

    async def open_browser(request: OpenSession) -> AsyncBrowserHandle:
        return await router.open_browser(
            PROVIDER_LOCAL, timeout=request.timeout, viewport=request.viewport, provider_options=switches
        )

    return open_browser
