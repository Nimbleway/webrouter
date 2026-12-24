"""A backend that hands back a PDF's raw bytes as the page: flagged everywhere; ``auto`` tries the next backend."""

from __future__ import annotations

import asyncio
from typing import Literal

import pytest

from tests.test_auto_extract_retry import TEXT, _chain, registered
from tests.test_extract_junk_pages import _serving
from web_router.constants_extract import MSG_EXTRACT_RAW_PDF
from web_router.exceptions_typed import ExtractFailedError
from web_router.providers._error_pages import junk, split_error_pages
from web_router.types import ExtractedDocument, ExtractRequest

__all__ = ["registered"]

FILING = "https://filings.example/download?id=42"
"""A PDF behind a URL with no ``.pdf`` suffix, so it goes down the web chain whether or not a parser is installed."""
NEWS = "https://news.example/story"
RAW = "%PDF-1.4 %���� 1 0 obj << /Producer /Creator /Title >> stream " + "x" * 200
COLLAPSED = "%PDF-1.4 %äüöß 2 0 obj <> stream x�=��"  # Nimble markdown for W3C dummy.pdf, shortened
PARSED = "# Quarterly report\n\nNet sales rose. The filing was saved as %PDF-1.7 by the exporter. " + TEXT


@pytest.mark.parametrize(
    ("content", "format_", "flagged"),
    [
        (RAW, "markdown", True),
        (f"\n  {RAW}", "markdown", True),
        (RAW, "html", True),
        ("%PDF-1.7\n%âãÏÓ\n1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n", "markdown", True),
        ("%PDF-1.5\r\n%µµµµ\r\n105 0 obj\r<</Linearized 1/L 48211/O 107>>\rendobj", "markdown", True),
        ("%PDF-1.3\n1 0 obj\n[/PDF /Text /ImageB]\nendobj\n", "markdown", True),
        ("%PDF-1.4\n%âãÏÓ\n4 0 obj\n612\nendobj\n" + "% padding\n" * 120, "markdown", True),
        ("%PDF-1.4 1 0 obj 5 0 R endobj", "markdown", True),
        ("%PDF-1.4\n1 0 obj\n/Catalog\nendobj\n", "markdown", True),
        ("%PDF-1.4\n1 0 obj\ntrue\nendobj\n", "markdown", True),
        ("%PDF-1.4\n1 0 obj\nfalse\nendobj\n", "markdown", True),
        ("%PDF-1.4\n1 0 obj\nnull\nendobj\n", "markdown", True),
        ("%PDF-1.7\n" + "% a comment line\n" * 50 + "1 0 obj\n<< /Type /Catalog >>\nendobj\n", "markdown", True),
        (
            "%PDF-1.4 %\ufffd\ufffd\ufffd\ufffd 1 0 obj << /Producer /Creator /Title /Author /Subject /Keywords /",
            "markdown",
            True,
        ),
        ("%PDF-1.5 %\u00b1\u00b2\u00b3\u00b4 %Created by a PDF tool v3.0 1 0 obj << /Pages 2 0 R", "markdown", True),
        ("%PDF-1.4 2 0 obj <> endobj", "markdown", False),
        ("%PDF-1.4 2 0 obj <>stream example", "markdown", False),
        ("%PDF-1.7\n%\\xe2\\xe3\n72107 0 obj\n<>stream\nh\u07bcTKo\x14", "markdown", True),
        ("%PDF-1.7\r\n%\u00e2\u00e3\r\n9 0 obj\r\n<>stream\r\nx\u0014", "markdown", True),
        ("%PDF-1.4 2 0 obj <> stream-length example", "markdown", False),
        (PARSED, "markdown", False),
        ("%PDF-1.7 Here is an example: 1 0 obj << /Type /Catalog >>", "markdown", False),
        ("%PDF-1.7\nHere is an example:\n1 0 obj\n<< /Type /Catalog >>\nendobj\n", "markdown", False),
        ("%PDF-1.7\n% Here is an example:\nThe object 1 0 obj << follows.", "markdown", False),
        ("%PDF-1.7\n% Example: 1 0 obj << /Type /Catalog >>\nHere is the guide.", "markdown", False),
        ("%PDF-1.7 %\u00e2\u00e3\n% Example: 1 0 obj << /Type /Catalog >>\nHere is the guide.", "markdown", False),
        ("%PDF-1.4 %\u00e2\u00e3\n%Created by a PDF tool\n1 0 obj\n<< /Pages 2 0 R >>", "markdown", True),
        ("%PDF is the marker a PDF file starts with. " + TEXT, "markdown", False),
        ("%PDF-1.7 is the header used by this format, version 1 0 of the spec. " + TEXT, "markdown", False),
        ("%PDF-1.7\n\nThe header comes first; each object then opens with its number. " + TEXT, "markdown", False),
        ("%PDF-1.7 opens the file, and the first object follows as 1 0 obj, then its body. " + TEXT, "markdown", False),
        ("%PDF-1.7 files hold objects like 1 0 obj, each closed by endobj. " + TEXT, "markdown", False),
        (f"<html><body><pre>{RAW}</pre></body></html>", "html", False),
    ],
    ids=[
        "raw",
        "leading-space",
        "raw-as-html",
        "catalog-first",
        "linearized-crlf",
        "array-first",
        "scalar-first-then-over-a-kilobyte",
        "reference-first-collapsed",
        "name-first",
        "true-first",
        "false-first",
        "null-first",
        "long-comment-block",
        "collapsed-live-payload",
        "collapsed-with-a-text-comment",
        "empty-hex-string",
        "missing-space-before-stream",
        "stream-against-its-dictionary",
        "stream-against-its-dictionary-crlf",
        "hyphenated-stream-in-prose",
        "parsed-text",
        "prose-before-an-example-object",
        "prose-line-before-an-example-object",
        "comment-then-prose-quoting-an-object",
        "comment-line-quoting-an-object",
        "header-comment-then-a-comment-line-quoting-an-object",
        "comments-on-and-after-the-header-line",
        "prose-about-it",
        "prose-opening-with-a-version",
        "version-line-then-prose",
        "guide-quoting-an-object-header",
        "guide-quoting-header-and-endobj",
        "html-quoting-it",
    ],
)
def test_only_a_body_that_is_a_pdf_file_is_flagged(
    content: str, format_: Literal["markdown", "html"], flagged: bool
) -> None:
    warnings = junk(ExtractedDocument(url=FILING, content=content, format=format_), FILING)

    assert (MSG_EXTRACT_RAW_PDF in warnings) is flagged


def _scalar_object_ending_at(end: int) -> str:
    """A PDF whose one scalar object's ``endobj`` ends at character ``end``, its value a run of digits."""
    head, tail = "%PDF-1.4\n1 0 obj\n", "\nendobj"
    return head + "9" * (end - len(head) - len(tail)) + tail


@pytest.mark.parametrize(("end", "flagged"), [(2048, True), (2049, False)])
def test_only_the_first_2048_characters_of_a_body_are_read(end: int, flagged: bool) -> None:
    content = _scalar_object_ending_at(end)

    assert (MSG_EXTRACT_RAW_PDF in junk(ExtractedDocument(url=FILING, content=content), FILING)) is flagged


@pytest.mark.parametrize(("gap", "flagged"), [(1024, True), (1025, False)])
def test_the_first_object_is_looked_for_in_the_kilobyte_after_the_header(gap: int, flagged: bool) -> None:
    content = "%PDF-1.4\n" + "%" * (gap - 1) + "\n1 0 obj\n<< /Type /Catalog >>\nendobj\n"

    assert (MSG_EXTRACT_RAW_PDF in junk(ExtractedDocument(url=FILING, content=content), FILING)) is flagged


def test_a_named_backend_keeps_the_raw_pdf_with_a_warning() -> None:
    kept, failures = split_error_pages([ExtractedDocument(url=FILING, content=RAW)], [FILING])

    assert failures == []
    assert [(document.content, document.warnings) for document in kept] == [(RAW, [MSG_EXTRACT_RAW_PDF])]


@pytest.mark.parametrize("body", [RAW, COLLAPSED], ids=["dictionary", "collapsed-stream"])
@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
def test_auto_reads_the_pdf_on_the_next_backend_and_keeps_the_sibling(
    registered: list[str], asynchronous: bool, body: str
) -> None:
    second = _serving("second", {FILING: PARSED})
    auto = _chain(registered, _serving("first", {FILING: body, NEWS: TEXT}), second)
    request = ExtractRequest(urls=[FILING, NEWS])
    try:
        response = asyncio.run(auto.aextract(request)) if asynchronous else auto.extract(request)
    finally:
        auto.close()

    assert [(document.url, document.content, document.warnings) for document in response.documents] == [
        (FILING, PARSED, []),
        (NEWS, TEXT, []),
    ]
    assert response.failures == []
    assert second.calls == [[FILING]], "only the URL that came back as raw bytes goes on down the chain"


def test_raw_pdf_stays_a_failure_when_no_backend_reads_it(registered: list[str]) -> None:
    auto = _chain(registered, _serving("first", {FILING: RAW}), _serving("second", {FILING: RAW}))
    try:
        with pytest.raises(ExtractFailedError) as raised:
            auto.extract(ExtractRequest(urls=[FILING]))
    finally:
        auto.close()

    assert f"[first] {MSG_EXTRACT_RAW_PDF}; then [second] {MSG_EXTRACT_RAW_PDF}" in str(raised.value)
