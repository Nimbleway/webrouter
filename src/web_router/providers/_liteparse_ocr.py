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
    LITEPARSE_SPARSE_IMAGE_COVERAGE,
    LITEPARSE_SPARSE_TEXT,
)
from web_router.exceptions import ProviderError


def ocr_failed(error: ProviderError) -> bool:
    """Whether the parse ended because OCR did, as when its language file cannot be downloaded."""
    return isinstance(error.original, ParseError) and LITEPARSE_OCR_FAILED in str(error.original)


def readable(result: ParseResult) -> bool:
    """Whether every page's text was in the file, so a parse without OCR missed no page.

    LiteParse stops at 1,000 pages by default, so a longer file has pages nobody checked.
    """
    return len(result.pages) == result.total_pages and all(_has_its_text(page) for page in result.pages)


def _has_its_text(page: ParsedPage) -> bool:
    """A page full of text stands whatever its images, as when OCR works; one with little may be a scan's caption."""
    stats = page.complexity
    if stats is None or not LITEPARSE_READABLE_REASONS.issuperset(stats.reasons):
        return False
    if LITEPARSE_SPARSE_TEXT not in stats.reasons:
        return True
    return not stats.full_page_image and stats.image_coverage < LITEPARSE_SPARSE_IMAGE_COVERAGE
