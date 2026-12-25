"""A page that answers every action in process, with a session's secrets in its text."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest

from web_router.exceptions import BrowserActionTimeoutError
from web_router.providers.base import AsyncBrowserHandle
from web_router.types import ExtractedDocument
from web_router.types_page import PageSnapshot, PageState, Screenshot

SECRET = "test-steel-key-0001"
URL = "https://example.com/"
CDP_URL = f"wss://connect.steel.dev?apiKey={SECRET}&sessionId=steel-session-1"
LEAK = f"at {CDP_URL} of steel-session-1 with {SECRET}"
"""Text a page or an error could echo, with every value of the session that must stay inside."""


@pytest.fixture
def page(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, dict[str, Any]]]:
    """Every page action answered here, with :data:`LEAK` in its text; returns the actions asked for."""
    asked: list[tuple[str, dict[str, Any]]] = []
    answers: dict[str, Any] = {
        "goto": PageState(url=URL, title="Example", status_code=200),
        "snapshot": PageSnapshot(url=URL, tree=f'- button "Go" [ref=e1] {LEAK}'),
        "read": ExtractedDocument(url=URL, content=f"Hello {LEAK}", format="text"),
        "screenshot": Screenshot(png=b"\x89PNG", width=1, height=1, url=URL),
    }

    def answering(name: str) -> Any:
        async def act(self: AsyncBrowserHandle, *args: Any, **kwargs: Any) -> Any:
            asked.append((name, kwargs))
            return answers[name]

        return act

    async def times_out(self: AsyncBrowserHandle, **_: Any) -> Any:
        raise BrowserActionTimeoutError("steel", self.session_id, "click", LEAK)

    for name in answers:
        monkeypatch.setattr(AsyncBrowserHandle, name, answering(name))
    monkeypatch.setattr(AsyncBrowserHandle, "click", times_out)
    return asked


@pytest.fixture
def page_text(monkeypatch: pytest.MonkeyPatch) -> Callable[[str], None]:
    """Sets the text of the page every read returns."""

    def set_text(content: str) -> None:
        async def read(self: AsyncBrowserHandle, **_: Any) -> ExtractedDocument:
            return ExtractedDocument(url=URL, content=content, format="text")

        monkeypatch.setattr(AsyncBrowserHandle, "read", read)

    return set_text
