"""Which backend read each page of an extract, for the response cache, which stores a page under its vendor.

Extract ``auto`` merges the pages several members read into one response that names only the first of them as its
``provider``. Each member's answer is noted here as it arrives, and a page of the merged response is told by the
URL and content its member gave it, which the merge never changes.
The document parser's needs no note: when it read a page, the response is named after it.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from web_router.types import ExtractedDocument, ExtractResponse


class PageVendors:
    """The members' answers of one extract call, in the order they arrived."""

    def __init__(self) -> None:
        self.answers: list[ExtractResponse] = []

    def of(self, page: ExtractedDocument, default: str) -> str:
        """The backend that read ``page``; ``default``, the response's own, when no member's answer holds it.

        The latest answer first: a URL goes on to a later member only when the earlier one's page was passed over.
        """
        for answer in reversed(self.answers):
            if any(read.url == page.url and read.content == page.content for read in answer.documents):
                return answer.provider
        return default


_NOTED: ContextVar[PageVendors | None] = ContextVar("web_router_page_vendors", default=None)


@contextmanager
def noting_vendors() -> Iterator[PageVendors]:
    """Collect which backend reads each page of the extract made inside the block."""
    vendors = PageVendors()
    token = _NOTED.set(vendors)
    try:
        yield vendors
    finally:
        _NOTED.reset(token)


def note_answer(answer: ExtractResponse) -> None:
    """Note one member's answer for the call collecting them, if any."""
    vendors = _NOTED.get()
    if vendors is not None:
        vendors.answers.append(answer)
