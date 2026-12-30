"""Gives the client one fixed message for a page the proxy did not open."""

from __future__ import annotations

from typing import TYPE_CHECKING

from web_router.mcp.navigation import NavigationGuard
from web_router_gateway.browser_worker.constants import MSG_PROXY_REFUSED, PROXY_ERROR_HEADER, PROXY_REFUSED_STATUS

if TYPE_CHECKING:
    from playwright.async_api import Page, Request, Response


def hide_refusals(page: Page, guard: NavigationGuard) -> None:
    """Have ``guard`` refuse what the proxy did not open, in ``page`` or in a frame or a popup of it.

    A frame or a popup whose site is only down is left alone: the page is still worth reading.
    """

    def check(response: Response) -> None:
        if PROXY_ERROR_HEADER not in response.headers or not response.request.is_navigation_request():
            return
        if response.status == PROXY_REFUSED_STATUS or _loads(page, response.request):
            guard.flag(MSG_PROXY_REFUSED)

    page.context.on("response", check)


def _loads(page: Page, request: Request) -> bool:
    from playwright.async_api import Error

    try:
        return bool(request.frame == page.main_frame)
    except Error:  # a popup's first request has no frame yet
        return False
