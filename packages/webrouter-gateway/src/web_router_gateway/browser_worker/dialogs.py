"""The alerts and questions a page puts up, which hold it until a person answers."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from web_router_gateway.browser_worker.constants import LONGEST_DIALOG

if TYPE_CHECKING:
    from playwright.async_api import Dialog, Page


class Dialogs:
    """The open ones, in the order they came. With nobody to see them, Playwright closes each itself."""

    def __init__(self, changed: Callable[[], None]) -> None:
        self._open: list[Dialog] = []
        self._changed = changed

    @property
    def first(self) -> dict[str, Any] | None:
        """The one to answer next: its ``kind``, ``message`` and the ``text`` a prompt suggests."""
        if not self._open:
            return None
        dialog = self._open[0]
        return {
            "kind": dialog.type,
            "message": dialog.message[:LONGEST_DIALOG],
            "text": dialog.default_value[:LONGEST_DIALOG],
        }

    def opened(self, dialog: Dialog) -> None:
        self._open.append(dialog)
        self._changed()

    def forget(self, page: Page) -> None:
        """Drop those of ``page``, which closed."""
        self._open = [dialog for dialog in self._open if dialog.page is not page]

    async def answer(self, accept: bool, text: str = "") -> None:
        """Answer the first, if there is one."""
        from playwright.async_api import Error

        if self._open:
            dialog = self._open.pop(0)
            self._changed()
            with contextlib.suppress(Error):  # its page went on without an answer
                await (dialog.accept(text) if accept else dialog.dismiss())

    async def dismiss(self) -> None:
        """Say no to all: a page nobody sees must not wait for an answer."""
        while self._open:
            await self.answer(accept=False)
