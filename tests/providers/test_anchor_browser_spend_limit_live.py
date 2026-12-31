"""Anchor sessions opened under a cost cap, checked live: the credit limit each is sent, and where each one ends.

Checked on 2026-12-29, through the hold the MCP server puts on a ``browser_open``. Anchor read back the limit
as the price the cap held, $0.0142 for one minute. A session that loaded nothing lived the whole minute and
spent $0.01083: the fee and the minute, as the price list has them. One that fetched 30 MB in its first 6
seconds was ended by Anchor 20 seconds in, with ``exit_reason: "credit_limit"``, having spent $0.0167. Anchor
ends a session some seconds after its data passes the limit, so a burst costs what it moved in that time.
"""

from __future__ import annotations

import asyncio
import os
from typing import Any

import httpx
import pytest

from web_router import AsyncBrowserHandle, AsyncWebRouter, prices
from web_router.constants_anchor import (
    ANCHOR_API_KEY_HEADER,
    ANCHOR_BASE_URL,
    ANCHOR_CREDIT_LIMIT_FIELD,
    ANCHOR_SESSION_PATH,
)
from web_router.mcp.budget import ConnectionBudget, browser_charged
from web_router.routing import Budget

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set"),
]

LIFETIME = 60
FILES = "https://proof.ovh.net/files/"
"""A public directory of test files; the page is opened first so the fetches below are same-origin."""
TEN_MEGABYTES = "https://proof.ovh.net/files/10Mb.dat"
FETCH = "async url => (await (await fetch(url)).arrayBuffer()).byteLength"


async def _opened(router: AsyncWebRouter) -> tuple[AsyncBrowserHandle, float]:
    """A one-minute Anchor session opened as the MCP server opens one under a cost cap, and what the cap held."""
    budget = ConnectionBudget(Budget(max_cost_usd=1.0))
    with budget.bound(), browser_charged(router, {"provider": "anchor", "timeout": LIFETIME}):
        handle = await router.open_browser("anchor", timeout=LIFETIME)
        return handle, budget.status()["reserved_usd"]


async def _ended(api: httpx.AsyncClient, session_id: str) -> dict[str, Any]:
    """The session as Anchor reports it once it has ended and its spend is set."""
    for _ in range(30):
        data: dict[str, Any] = (await api.get(ANCHOR_SESSION_PATH.format(session_id=session_id))).json()["data"]
        if data["status"] != "running" and float(data["credits_used"] or 0) > 0:
            return data
        await asyncio.sleep(5)
    pytest.fail("Anchor did not end the session")


def _api() -> httpx.AsyncClient:
    headers = {ANCHOR_API_KEY_HEADER: os.environ["ANCHOR_API_KEY"]}
    return httpx.AsyncClient(base_url=ANCHOR_BASE_URL, headers=headers, timeout=30)


async def _fetch_thirty_megabytes(cdp_url: str) -> str | None:
    """Fetch the test file three times in a page of the session, and say what stopped a fetch when one was.

    Anchor may end the session under a fetch, which closes the page: the one failure expected here. It is handed
    back, not dropped, so a fetch that failed for another reason shows in the test that then finds the session
    still running. Connecting and opening the page are not expected to fail, so their errors are raised.
    """
    from playwright.async_api import Error, async_playwright

    async with async_playwright() as playwright:
        browser = await playwright.chromium.connect_over_cdp(cdp_url)
        page = await browser.contexts[0].new_page()
        await page.goto(FILES)
        try:
            for _ in range(3):
                await page.evaluate(FETCH, TEN_MEGABYTES)
        except Error as error:
            return f"{type(error).__name__}: {str(error).splitlines()[0]}"
    return None


async def test_live_a_session_under_a_cost_cap_is_ended_by_anchor_once_its_data_has_spent_the_price_held() -> None:
    async with AsyncWebRouter() as router, _api() as api:
        handle, held = await _opened(router)
        opened = (await api.get(ANCHOR_SESSION_PATH.format(session_id=handle.session_id))).json()["data"]
        stopped = await _fetch_thirty_megabytes(handle.cdp_url)
        ended = await _ended(api, handle.session_id)
        await handle.release()

    assert opened["configuration"]["session"][ANCHOR_CREDIT_LIMIT_FIELD] == pytest.approx(held)
    assert ended["exit_reason"] == "credit_limit", f"what stopped the fetches, if anything did: {stopped}"
    assert ended["duration"] < LIFETIME
    assert float(ended["credits_used"]) >= held, "the fee, the seconds and the data all counted"


async def test_live_an_idle_session_under_a_cost_cap_lives_its_lifetime_and_spends_its_fee_and_its_minute() -> None:
    row = prices.price("anchor", "open_browser")
    assert row is not None and row.session_usd and row.estimate_usd
    async with AsyncWebRouter() as router, _api() as api:
        handle, held = await _opened(router)
        ended = await _ended(api, handle.session_id)
        await handle.release()

    assert ended["exit_reason"] == "max_duration"
    assert float(ended["credits_used"]) == pytest.approx(row.session_usd + row.estimate_usd, abs=1e-4)
    assert float(ended["credits_used"]) < held
