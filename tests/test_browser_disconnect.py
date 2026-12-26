"""An async browser session whose connection is closed while the session goes on."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from tests.test_browser_actions import FakeBrowserProvider, _Ledger, ledger, provider  # noqa: F401
from web_router.exceptions import StaleElementError
from web_router.types import BrowserRequest


async def test_a_disconnected_session_connects_again_without_its_hook_or_its_refs(
    ledger: _Ledger,  # noqa: F811
    provider: FakeBrowserProvider,  # noqa: F811
) -> None:
    connected: list[Any] = []

    async def hook(page: Any) -> None:
        connected.append(page)

    browser = await provider.aopen(BrowserRequest())
    await browser.disconnect()  # nothing to close yet
    browser.on_connect(hook)
    await browser.snapshot()

    await browser.disconnect()

    assert (ledger.names().count("browser.close"), provider.released) == (1, [])
    with pytest.raises(StaleElementError):
        await browser.click(ref="e2")
    await browser.read()
    assert (ledger.names().count("connect"), len(connected)) == (2, 1)
    await browser.release()


async def test_the_page_a_hook_returns_is_the_one_driven(
    ledger: _Ledger,  # noqa: F811
    provider: FakeBrowserProvider,  # noqa: F811
) -> None:
    pages: list[Any] = []

    async def another(page: Any) -> Any:
        pages.extend([page, copy.copy(page)])
        return pages[1]

    browser = await provider.aopen(BrowserRequest())
    browser.on_connect(another)
    await browser.read()

    assert browser._actions()._page is pages[1] is not pages[0]
    await browser.release()
