"""LiteParse when OCR cannot run: its language file is a download, refused here as on a machine kept off GitHub.

The parser is the real one, so these also hold the wording its OCR failure is recognised by.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from liteparse import LiteParse, ParseError, ParseTimeoutError

from tests.deadline_helpers import DEADLINE, _Clock
from tests.providers.test_liteparse import URL, _provider
from web_router.exceptions import DeadlineExceededError, ProviderError
from web_router.providers._deadline import call_deadline
from web_router.types import ExtractRequest
from web_router.types_errors import ERROR_KIND_TIMEOUT

TEXT = "Quarterly revenue grew"
LINE = f"BT /F1 24 Tf 72 720 Td ({TEXT}) Tj ET"
FULL = "".join(f"BT /F1 11 Tf 40 {760 - row * 14} Td ({TEXT} in every region we sell to) Tj ET " for row in range(40))
SMALL_PRINT = "".join(
    f"BT /F1 6 Tf 40 {770 - row * 7} Td (the seller gives no warranty for any loss under clause {row}) Tj ET "
    for row in range(12)
)
HEADER_AND_FOOTER = f"BT /F1 11 Tf 72 760 Td ({TEXT}) Tj ET BT /F1 11 Tf 280 20 Td (Page 3 of 9) Tj ET"
LARGE_TEXT = "".join(f"BT /F1 24 Tf 40 {500 - row * 30} Td ({TEXT} in every region) Tj ET " for row in range(6))
WIDE_SCAN = "q 612 0 0 673 0 0 cm /I Do Q "
STRIPS = "".join(f"q 540 0 0 12 36 {40 + 12 * row} cm /I Do Q " for row in range(55))
TILES = "".join(f"q 20 0 0 20 {36 + 20 * (tile % 27)} {40 + 20 * (tile // 27)} cm /I Do Q " for tile in range(27 * 33))
STAMPED_SCAN = "/Subtype /Stamp /Rect [56 60 556 710] /AP << /N 5 0 R >>"
TYPED_COMMENT = "/Subtype /FreeText /Rect [72 400 372 430] /Contents (Approved by finance) /DA (/F1 12 Tf)"
LINK = "/Subtype /Link /Rect [72 715 300 745] /A << /S /URI /URI (https://example.com) >>"
SCAN_IN_FORM = "q 500 0 0 650 56 60 cm /I Do Q"
CLOSED_PORT = "http://127.0.0.1:9"

pytestmark = pytest.mark.usefixtures("public_dns")


def _image(share: float) -> str:
    """An image over ``share`` of the page, standing for a figure or a scan."""
    return f"q {612 * share**0.5} 0 0 {792 * share**0.5} 0 0 cm /I Do Q "


def _pdf(*pages: str, annotation: str = "") -> bytes:
    """A PDF of these page contents, with ``annotation`` on each. The parser rebuilds the missing reference table."""
    kids = " ".join(f"{10 + 2 * index} 0 R" for index in range(len(pages)))
    objects = {
        1: "<< /Type /Catalog /Pages 2 0 R >>",
        2: f"<< /Type /Pages /Kids [{kids}] /Count {len(pages)} >>",
        3: "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        4: "<< /Type /XObject /Subtype /Image /Width 2 /Height 2 /ColorSpace /DeviceGray /BitsPerComponent 8"
        " /Filter /ASCIIHexDecode /Length 9 >>\nstream\n00FFFF00>\nendstream",
        5: "<< /Type /XObject /Subtype /Form /BBox [0 0 612 792] /Resources << /XObject << /I 4 0 R >> >>"
        f" /Length {len(SCAN_IN_FORM)} >>\nstream\n{SCAN_IN_FORM}\nendstream",
    }
    annotations = f" /Annots [<< /Type /Annot {annotation} >>]" if annotation else ""
    for index, content in enumerate(pages):
        objects[10 + 2 * index] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents {11 + 2 * index} 0 R"
            f" /Resources << /Font << /F1 3 0 R >> /XObject << /I 4 0 R /Form 5 0 R >> >>{annotations} >>"
        )
        objects[11 + 2 * index] = f"<< /Length {len(content)} >>\nstream\n{content}\nendstream"
    body = "".join(f"{number} 0 obj\n{obj}\nendobj\n" for number, obj in objects.items())
    return f"%PDF-1.4\n{body}trailer\n<< /Root 1 0 R >>\n%%EOF\n".encode()


@pytest.fixture(autouse=True)
def no_ocr_language_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """No copy on the machine, and a download that is refused before it leaves it."""
    for home in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CACHE_HOME", "XDG_DATA_HOME"):
        monkeypatch.setenv(home, str(tmp_path))
    for name in ("HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, CLOSED_PORT)
        monkeypatch.setenv(name.lower(), CLOSED_PORT)
    for name in ("NO_PROXY", "no_proxy", "TESSDATA_PREFIX"):
        monkeypatch.delenv(name, raising=False)


def _extract(data: bytes, *, is_async: bool = False) -> str:
    provider = _provider(body=data)
    request = ExtractRequest(urls=[URL])

    async def run() -> str:
        try:
            return (await provider.aextract(request)).documents[0].content
        finally:
            await provider.aclose()

    if is_async:
        return asyncio.run(run())
    try:
        return provider.extract(request).documents[0].content
    finally:
        provider.close()


@pytest.mark.parametrize("is_async", [False, True])
def test_a_text_pdf_is_read_when_the_ocr_language_file_cannot_be_downloaded(is_async: bool) -> None:
    assert _extract(_pdf(LINE), is_async=is_async) == TEXT


@pytest.mark.parametrize(
    "pages",
    [
        pytest.param(["q 120 0 0 60 72 640 cm /I Do Q " + LINE], id="a logo by the text"),
        pytest.param([LINE, SMALL_PRINT], id="small print alone"),
        pytest.param([LINE, _image(0.4) + FULL], id="a figure in full text"),
    ],
)
def test_an_image_does_not_make_a_text_page_unread(pages: list[str]) -> None:
    assert TEXT in _extract(_pdf(*pages))


def test_a_link_does_not_make_a_text_page_unread() -> None:
    assert TEXT in _extract(_pdf(LINE, annotation=LINK))


@pytest.mark.parametrize("is_async", [False, True])
@pytest.mark.parametrize("annotation", [STAMPED_SCAN, TYPED_COMMENT], ids=["a scan in a stamp", "a typed comment"])
def test_words_only_an_annotation_holds_fail_the_file_rather_than_going_missing(
    annotation: str, is_async: bool
) -> None:
    with pytest.raises(ProviderError, match="OCR failed"):
        _extract(_pdf(LINE, annotation=annotation), is_async=is_async)


def test_a_file_longer_than_liteparse_reads_fails_rather_than_losing_its_last_pages() -> None:
    with pytest.raises(ProviderError, match="OCR failed"):
        _extract(_pdf(*[LINE] * 1001))


@pytest.mark.parametrize("is_async", [False, True])
@pytest.mark.parametrize(
    "pages",
    [
        pytest.param([_image(1)], id="a scan"),
        pytest.param([LINE, _image(1)], id="a text page and a scan"),
        pytest.param([LINE, "60 60 400 500 re f"], id="a text page and one of drawn shapes"),
        pytest.param([_image(0.9) + LINE], id="a scan LiteParse calls sparse text only"),
        pytest.param([_image(0.7) + LINE], id="a scan with margins"),
        pytest.param([_image(0.4) + LINE], id="a small scan with a caption"),
        pytest.param(["q 480 0 0 200 40 330 cm /I Do Q " + LARGE_TEXT], id="large text over a small scan"),
        pytest.param([WIDE_SCAN + SMALL_PRINT], id="small print over a scan"),
        pytest.param([LINE, WIDE_SCAN + SMALL_PRINT], id="a text page and small print over a scan"),
        pytest.param(["/Form Do " + LINE], id="a scan inside a form"),
        pytest.param([STRIPS + LINE], id="a scan in strips"),
        pytest.param([TILES + LINE], id="a scan in tiles"),
        pytest.param([LINE, STRIPS + SMALL_PRINT], id="a text page and small print over a scan in strips"),
        pytest.param([STRIPS + HEADER_AND_FOOTER], id="a scan in strips between a header and a footer"),
    ],
)
def test_a_page_that_needed_ocr_fails_the_file_rather_than_going_missing(pages: list[str], is_async: bool) -> None:
    with pytest.raises(ProviderError, match="OCR failed"):
        _extract(_pdf(*pages), is_async=is_async)


@pytest.mark.parametrize("is_async", [False, True])
def test_a_second_parse_that_runs_out_of_time_is_a_timeout(monkeypatch: pytest.MonkeyPatch, is_async: bool) -> None:
    errors = [ParseError("OCR failed: no language file"), ParseTimeoutError("too slow", source="<bytes>", timeout=1.0)]

    def fail(self: LiteParse, data: Any) -> None:
        raise errors.pop(0)

    monkeypatch.setattr("web_router.providers.liteparse.LiteParse.parse", fail)
    with pytest.raises(ProviderError) as raised:
        _extract(_pdf(LINE), is_async=is_async)

    assert raised.value.kind == ERROR_KIND_TIMEOUT


@pytest.mark.parametrize("is_async", [False, True])
def test_a_failure_that_is_not_ocrs_is_not_parsed_again(monkeypatch: pytest.MonkeyPatch, is_async: bool) -> None:
    parses: list[bytes] = []

    def fail(self: LiteParse, data: bytes) -> None:
        parses.append(data)
        raise ParseError("not a PDF")

    monkeypatch.setattr("web_router.providers.liteparse.LiteParse.parse", fail)
    with pytest.raises(ProviderError, match="not a PDF"):
        _extract(_pdf(LINE), is_async=is_async)

    assert len(parses) == 1


def test_no_second_parse_starts_once_the_first_used_up_the_call(clock: _Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    parses: list[bytes] = []

    def fail(self: LiteParse, data: bytes) -> None:
        parses.append(data)
        clock.now += DEADLINE
        raise ParseError("OCR failed: no language file")

    monkeypatch.setattr("web_router.providers.liteparse.LiteParse.parse", fail)
    with call_deadline(DEADLINE), pytest.raises(DeadlineExceededError):
        _extract(_pdf(LINE))

    assert len(parses) == 1
