"""Anchor browser sessions checked live: headless, viewport, both timeouts and the session statuses.

Checked on 2026-12-11. Anchor reported each option back under the session's
``configuration`` as sent, the timeouts in minutes, and the page measured the
viewport and showed whether it had a window frame. ``running`` and ``completed``
are the statuses it reported while open and once ended.

On 2026-12-28 a session was also found to outlive its CDP client, which is part
of why ``auto`` tries Anchor first: see ``AUTO_BROWSER_PREFERRED``. The same day
Anchor read stealth, CAPTCHA solving and the proxy back as sent, and a session
asked for a German proxy exited from Germany. On 2026-12-29 Anchor refused its
solver with neither a proxy nor a profile, and opened it beside a profile.
"""

from __future__ import annotations

import json
import os
import time
import uuid

import httpx
import pytest

from tests.providers._browser_live import state_after_release
from web_router import ProviderError, WebRouter
from web_router.constants_anchor import (
    ANCHOR_API_KEY_HEADER,
    ANCHOR_BASE_URL,
    ANCHOR_SESSION_PATH,
    ANCHOR_SESSION_STATES,
)
from web_router.providers.anchor import AnchorBrowserProvider

VIEWPORT = {"width": 1024, "height": 768}
PAGE = "https://example.com"
SECONDS_WITHOUT_A_CLIENT = 10
COUNTRY_PAGE = "https://api.country.is/"
"""Answers with the country the request came from, as JSON."""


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


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
def test_live_session_outlives_its_cdp_client() -> None:
    """A second CDP client finds the page the first one left, and what that page stored.

    Each client is its own Playwright, stopped before the next starts, so the
    page was kept by Anchor and not by a connection left open.
    """
    from playwright.sync_api import sync_playwright

    provider = AnchorBrowserProvider()
    with WebRouter() as router, router.open_browser(provider, timeout=180) as browser:
        with sync_playwright() as playwright:
            context = playwright.chromium.connect_over_cdp(browser.cdp_url).contexts[0]
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(PAGE)
            page.evaluate("() => localStorage.setItem('kept', 'yes')")
        time.sleep(SECONDS_WITHOUT_A_CLIENT)
        state = browser.status()
        with sync_playwright() as playwright:
            contexts = playwright.chromium.connect_over_cdp(browser.cdp_url).contexts
            pages = [page for context in contexts for page in context.pages if page.url.startswith(PAGE)]
            kept = [page.evaluate("() => localStorage.getItem('kept')") for page in pages]

    assert state == "running"
    assert kept == ["yes"], "one page, the first client's, with what it stored"


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
def test_live_session_reads_back_stealth_and_the_solver_and_exits_from_its_proxy_country() -> None:
    """Anchor reads stealth, CAPTCHA solving and the proxy back as sent, and the session exits from that country.

    Germany, because a session with no proxy exits from the United States. An
    option read back is one Anchor took, not proof of what it then did: for
    stealth and the solver that is the challenge page in ``test_anchor_browser.py``.
    """
    from playwright.sync_api import sync_playwright

    provider = AnchorBrowserProvider()
    headers = {ANCHOR_API_KEY_HEADER: os.environ["ANCHOR_API_KEY"]}
    with (
        WebRouter() as router,
        httpx.Client(base_url=ANCHOR_BASE_URL, headers=headers) as api,
        router.open_browser(provider, stealth="low", solve_captchas=True, proxy_country="DE", timeout=180) as browser,
    ):
        session = api.get(ANCHOR_SESSION_PATH.format(session_id=browser.session_id)).json()["data"]
        with sync_playwright() as playwright:
            context = playwright.chromium.connect_over_cdp(browser.cdp_url).contexts[0]
            page = context.pages[0] if context.pages else context.new_page()
            page.goto(COUNTRY_PAGE)
            exit_country = json.loads(page.inner_text("body"))["country"]

    configuration = session["configuration"]
    assert configuration["browser"]["extra_stealth"] == {"active": True}
    assert configuration["browser"]["captcha_solver"] == {"active": True}
    proxy = configuration["session"]["proxy"]
    assert (proxy["active"], proxy["country_code"]) == (True, "de")
    assert exit_country == "DE"


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
def test_live_anchor_refuses_its_solver_alone_and_opens_it_beside_a_profile_or_a_proxy() -> None:
    """Why ``solve_captchas=True`` needs a proxy or a profile here: Anchor answers 400 with neither.

    The solver alone goes through ``provider_options``, which the provider's own check does not read, so the
    refusal is Anchor's. The profile is only a name: nothing is saved to it, and it is deleted afterwards. The
    proxy switched on in ``provider_options`` is Anchor's own; a caller's own proxy was not tried.
    """
    provider = AnchorBrowserProvider()
    name = f"web-router-test-{uuid.uuid4().hex[:8]}"
    headers = {ANCHOR_API_KEY_HEADER: os.environ["ANCHOR_API_KEY"]}
    proxy = {"session": {"proxy": {"active": True}}}
    try:
        with WebRouter() as router:
            with pytest.raises(ProviderError, match="HTTP 400") as refused:
                router.open_browser(provider, provider_options={"browser": {"captcha_solver": {"active": True}}})
            with router.open_browser(provider, solve_captchas=True, profile=name, timeout=60) as browser:
                state = browser.status()
            with router.open_browser(provider, solve_captchas=True, provider_options=proxy, timeout=60) as browser:
                proxied = browser.status()
    finally:
        with httpx.Client(base_url=ANCHOR_BASE_URL, headers=headers) as api:
            api.delete(f"/v1/profiles/{name}")

    assert "proxy" in str(refused.value)
    assert (state, proxied) == ("running", "running")
