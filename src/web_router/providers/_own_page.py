"""Which page a browser handle drives once it connects: the one the browser started with, or a new one."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TypeVar

from web_router.constants_browse import BROWSER_OWN_PAGE_PROVIDERS

_PageT = TypeVar("_PageT")


def adopted_page(provider: str, pages: Sequence[_PageT]) -> _PageT | None:
    """The context's first page, or ``None`` when the handle should open a page of its own.

    ``None`` when there is no page yet, and when ``provider`` is in :data:`BROWSER_OWN_PAGE_PROVIDERS`: its browser
    starts with a page that cannot be driven. Every other backend's first page is its default, carrying its profile.
    """
    if not pages or provider in BROWSER_OWN_PAGE_PROVIDERS:
        return None
    return pages[0]
