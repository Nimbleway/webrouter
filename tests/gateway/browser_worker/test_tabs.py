"""Which of the tabs a page opens are closed."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from typing import Any

import pytest

from web_router.mcp.navigation import NavigationPolicy
from web_router_gateway.browser_worker.tabs import close_refused_tabs

PRIVATE = "http://10.0.0.1/"


class _Tab:
    """A tab at ``url``. One that is ``stuck`` does not close, and one that is ``gone`` had closed already."""

    def __init__(self, url: str, *, stuck: bool = False, gone: bool = False) -> None:
        self.url, self.closed = url, gone
        self._fails = stuck or gone
        self.moved: Any = None

    def on(self, event: str, check: Any) -> None:
        assert event == "framenavigated"
        self.moved = check

    def is_closed(self) -> bool:
        return self.closed

    async def close(self) -> None:
        if self._fails:
            raise RuntimeError(self.url)
        self.closed = True


async def _opened(tab: _Tab) -> _Tab:
    watching: dict[str, Any] = {}
    page: Any = SimpleNamespace(context=SimpleNamespace(on=watching.__setitem__))
    close_refused_tabs(page, NavigationPolicy(allow_private=False))
    await watching["page"](tab)
    return tab


@pytest.mark.parametrize(
    ("url", "closed"),
    [
        (PRIVATE, True),
        ("file:///etc/passwd", True),
        ("https://login.example.com/", False),
        ("about:blank", False),
        ("blob:https://shop.example.com/1", False),
        ("chrome-error://chromewebdata/", False),
    ],
)
async def test_only_a_tab_at_a_refused_address_is_closed_at_once_or_when_it_moves_there(url: str, closed: bool) -> None:
    arrived = await _opened(_Tab(url))
    moved = await _opened(_Tab("https://shop.example.com/"))
    moved.url = url
    await moved.moved()

    assert (arrived.closed, moved.closed) == (closed, closed)


@pytest.mark.parametrize(("tab", "logged"), [(_Tab(PRIVATE, stuck=True), 1), (_Tab(PRIVATE, gone=True), 0)])
async def test_a_tab_that_does_not_close_is_logged_without_its_address(
    caplog: pytest.LogCaptureFixture, tab: _Tab, logged: int
) -> None:
    with caplog.at_level(logging.WARNING):
        await _opened(tab)

    assert [("RuntimeError" in text, "10.0.0.1" in text) for text in caplog.messages] == [(True, False)] * logged
