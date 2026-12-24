"""What LiteParse's parse does when OCR cannot run: which failures are OCR's, and which text stands without it.

Kept apart from :mod:`web_router.providers.liteparse` so that file stays short.
LiteParse runs OCR on a page with little text too, so an OCR failure can end the
parse of a file that needed none. A second parse without OCR reads such a file,
but it also answers for a scan, with nothing or with an empty code block, and
says nothing of the page it missed. So its answer stands only when every page's
text was in the file.
"""

from __future__ import annotations

from liteparse import ParsedPage, ParseError, ParseResult

from web_router.constants_liteparse import (
    LITEPARSE_OCR_FAILED,
    LITEPARSE_READABLE_REASONS,
    LITEPARSE_SCAN_IMAGE_COVERAGE,
)
from web_router.exceptions import ProviderError


def ocr_failed(error: ProviderError) -> bool:
    """Whether the parse ended because OCR did, as when its language file cannot be downloaded."""
    return isinstance(error.original, ParseError) and LITEPARSE_OCR_FAILED in str(error.original)


def readable(result: ParseResult) -> bool:
    """Whether every page's text was in the file, so a parse without OCR missed no page."""
    return all(_has_its_text(page) for page in result.pages)


def _has_its_text(page: ParsedPage) -> bool:
    """A page LiteParse has no reason to call unread, and whose images are too small to be a scan of it."""
    stats = page.complexity
    return (
        stats is not None
        and LITEPARSE_READABLE_REASONS.issuperset(stats.reasons)
        and not stats.full_page_image
        and stats.image_coverage < LITEPARSE_SCAN_IMAGE_COVERAGE
    )
