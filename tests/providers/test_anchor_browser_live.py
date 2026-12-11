"""Anchor browser sessions checked live: headless, viewport, both timeouts and the session statuses.

Checked on 2026-12-11. Anchor reported each option back under the session's
``configuration`` as sent, the timeouts in minutes, and the page measured the
viewport and showed whether it had a window frame. ``running`` and ``completed``
are the statuses it reported while open and once ended.
"""

from __future__ import annotations

import os

import httpx
import pytest

from tests.providers._browser_live import state_after_release
from web_router import WebRouter
from web_router.constants_anchor import (
    ANCHOR_API_KEY_HEADER,
    ANCHOR_BASE_URL,
    ANCHOR_SESSION_PATH,
    ANCHOR_SESSION_STATES,
)
from web_router.providers.anchor import AnchorBrowserProvider

VIEWPORT = {"width": 1024, "height": 768}


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
@pytest.mark.parametrize("headless", [True, False], ids=["headless", "headful"])
def test_live_session_serves_headless_viewport_and_both_timeouts(headless: bool) -> None:
    """Anchor reads back each option as sent, the page measures the viewport, and the statuses are in the table.

    The session is read from Anchor itself, not the handle, which answers from
    memory once released. A headless page has no window frame, so its outer
    height equals its inner height; a headful one's is taller.
    """
    from playwright.sync_api import sync_playwright

    provider = AnchorBrowserProvider()
    headers = {ANCHOR_API_KEY_HEADER: os.environ["ANCHOR_API_KEY"]}
    with WebRouter() as router, httpx.Client(base_url=ANCHOR_BASE_URL, headers=headers) as api:
        with router.open_browser(
            provider, headless=headless, viewport=VIEWPORT, timeout=180, idle_timeout=120
        ) as browser:
            session_path = ANCHOR_SESSION_PATH.format(session_id=browser.session_id)
            session = api.get(session_path).json()["data"]
            with sync_playwright() as playwright:
                context = playwright.chromium.connect_over_cdp(browser.cdp_url).contexts[0]
                page = context.pages[0] if context.pages else context.new_page()
                page.goto("https://example.com")
                inner_width, inner_height, outer_height = page.evaluate(
                    "() => [window.innerWidth, window.innerHeight, window.outerHeight]"
                )
        assert browser.released
        assert state_after_release(provider, browser.session_id) == "released"
        ended = api.get(session_path).json()["data"]["status"]

    configuration = session["configuration"]
    assert configuration["browser"]["headless"] == {"active": headless}
    assert configuration["browser"]["viewport"] == VIEWPORT
    assert configuration["session"]["timeout"] == {"max_duration": 3, "idle_timeout": 2}
    assert (inner_width, inner_height) == (VIEWPORT["width"], VIEWPORT["height"])
    assert (outer_height == inner_height) is headless, "only a headless page has no window frame"
    assert ANCHOR_SESSION_STATES[session["status"]] == "running"
    assert ANCHOR_SESSION_STATES[ended] == "released"
