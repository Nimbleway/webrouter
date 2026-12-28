"""What the operator lets a model's browser open: ``file:`` URLs, private addresses, and which sites.

Apart from :mod:`web_router.mcp.navigation`, which enforces them, so that file stops growing. The first two
are read from the real environment when a session opens.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import TYPE_CHECKING

from web_router._hostnames import browser_host
from web_router._hosts import host_address, is_loopback, is_private
from web_router.constants import (
    BROWSER_ACTION_TIMEOUT,
    ENV_MCP_BROWSER_ALLOW_FILE_URLS,
    MCP_BROWSER_BLANK_URL,
    MCP_TRUE_VALUES,
    MS_PER_SECOND,
)
from web_router.constants_mcp_env import (
    ENV_MCP_PRIVATE_URLS,
    MCP_LOG_BROWSER_NOT_RESET,
    MCP_LOG_BROWSER_TAB_NOT_CLOSED,
    MCP_MSG_BROWSER_REFUSED_PRIVATE,
    MCP_MSG_BROWSER_REFUSED_SITE,
    MCP_PRIVATE_URLS_OFF,
)
from web_router.constants_urls import LOCALHOST_SUFFIX
from web_router.mcp.env_policy import switch

if TYPE_CHECKING:
    from playwright.async_api import Page, Request

_LOG = logging.getLogger(__name__)


def files_allowed() -> bool:
    """Whether the operator has opted in to ``file:`` URLs through the environment."""
    return os.environ.get(ENV_MCP_BROWSER_ALLOW_FILE_URLS, "").strip().lower() in MCP_TRUE_VALUES


def private_allowed() -> bool:
    """Whether loopback and private-network addresses may be opened: no unless the operator set it to ``on``.

    Raises:
        ConfigurationError: for a value :data:`ENV_MCP_PRIVATE_URLS` does not take.
    """
    return switch(ENV_MCP_PRIVATE_URLS) != MCP_PRIVATE_URLS_OFF


def private_refusal(host: str) -> str | None:
    """Why ``host`` -- a name or a resolved address -- is refused when private addresses are off, or ``None``.

    Any ``*.localhost`` name counts as loopback: Chromium answers it with loopback itself, without asking DNS.
    """
    name = host.lower().rstrip(".")
    if is_loopback(name) or name.endswith(LOCALHOST_SUFFIX) or is_private(host):
        return MCP_MSG_BROWSER_REFUSED_PRIVATE.format(env_var=ENV_MCP_PRIVATE_URLS)
    return None


def site_refusal(host: str, sites: tuple[str, ...]) -> str | None:
    """Why a page on ``host`` is refused when only ``sites`` and their subdomains may be opened, or ``None``."""
    name = browser_host(host)  # as the browser writes it, so an international name matches its ``xn--`` form
    if name and any(name == site or name.endswith(f".{site}") for site in sites):
        return None
    return MCP_MSG_BROWSER_REFUSED_SITE.format(sites=", ".join(sites))


def same_host(host: str, cdp_host: str | None) -> bool:
    """Whether ``host`` reaches the machine ``cdp_host`` names."""
    if cdp_host is None:
        return False
    # 127.0.0.1, localhost and [::1] all reach a debugger listening on loopback.
    address = host_address(host)
    same = host == cdp_host or (address is not None and address == host_address(cdp_host))
    return same or (is_loopback(host) and is_loopback(cdp_host))


def is_subframe(request: Request) -> bool:
    try:
        return request.frame.parent_frame is not None
    except Exception:
        # A service worker's request has no frame; it navigates nothing.
        return False


async def leave(page: Page, *, close_others: bool) -> None:
    """Send ``page`` to ``about:blank``. ``close_others`` closes the session's other tabs too: no tool reaches them."""
    try:
        await page.goto(MCP_BROWSER_BLANK_URL, timeout=BROWSER_ACTION_TIMEOUT * MS_PER_SECOND)
    except Exception as error:
        _LOG.warning(MCP_LOG_BROWSER_NOT_RESET, type(error).__name__)
    if close_others:
        await asyncio.gather(*(close(tab) for tab in page.context.pages if tab is not page))


async def close(tab: Page) -> None:
    """Close a tab no tool reaches. One that does not close is logged: the action it opened in is refused anyway."""
    try:
        await asyncio.wait_for(tab.close(), BROWSER_ACTION_TIMEOUT)
    except Exception as error:
        _LOG.warning(MCP_LOG_BROWSER_TAB_NOT_CLOSED, type(error).__name__)
