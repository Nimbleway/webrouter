"""The alerts and questions a page puts up, which hold it until a person answers."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from web_router_gateway.browser_worker.constants import LONGEST_ANSWER, LONGEST_DIALOG

if TYPE_CHECKING:
    from playwright.async_api import Dialog, Page


class Dialogs:
    """The open ones, in the order they came. With nobody to see them, Playwright closes each itself."""

    def __init__(self, changed: Callable[[], None]) -> None:
        self._open: list[tuple[int, Dialog]] = []
        self._came = 0
        self._changed = changed

    @property
    def first(self) -> dict[str, Any] | None:
        """The one to answer next: its ``id``, ``kind`` and ``message``, and the ``text`` a prompt suggests.

        The ``url`` is of its tab, which need not be the one in front.
        """
        if not self._open:
            return None
        number, dialog = self._open[0]
        return {
            "id": number,
            "url": dialog.page.url if dialog.page else "",
            "kind": dialog.type,
            "message": dialog.message[:LONGEST_DIALOG],
            "text": dialog.default_value[:LONGEST_ANSWER],
        }

    def opened(self, dialog: Dialog) -> None:
        self._came += 1
        self._open.append((self._came, dialog))
        self._changed()

    def forget(self, page: Page) -> None:
        """Drop those of ``page``, which closed."""
        self._open = [one for one in self._open if one[1].page is not page]

    async def answer(self, accept: bool, text: str = "") -> None:
        """Answer the first, if there is one."""
        from playwright.async_api import Error

        if self._open:
            _, dialog = self._open.pop(0)
            self._changed()
            with contextlib.suppress(Error):  # its page went on without an answer
                await (dialog.accept(text) if accept else dialog.dismiss())

    async def dismiss(self) -> None:
        """Say no to all: a page nobody sees must not wait for an answer."""
        while self._open:
            await self.answer(accept=False)
