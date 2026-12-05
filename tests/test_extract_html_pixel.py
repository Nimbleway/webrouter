"""HTML image-only tracking pixels: flagged everywhere; ``auto`` fails over to the next backend."""

from __future__ import annotations

import asyncio

import pytest

from tests.test_auto_extract_retry import TEXT, _chain, registered
from tests.test_extract_junk_pages import ROOMS, _extract, _serving
from web_router.constants_extract import MSG_EXTRACT_NEAR_EMPTY, MSG_EXTRACT_TRACKER_PIXEL
from web_router.exceptions_typed import ExtractFailedError
from web_router.providers._error_pages import junk
from web_router.types import ExtractedDocument, ExtractFailure, ExtractRequest

__all__ = ["registered"]

OTHER = "https://www.rentals.example/rooms/99"
HTML_PIXEL = '<html><body><img width="1" height="1" alt="tracking pixel"></body></html>'
HTML_PAGE = f"<html><body><article><p>{TEXT}</p></article></body></html>"


@pytest.mark.parametrize(
    ("html_body", "expected"),
    [
        (HTML_PIXEL, [MSG_EXTRACT_TRACKER_PIXEL]),
        (
            '<html><body><img src="https://t.example/p.gif" width="1" height="1"></body></html>',
            [MSG_EXTRACT_TRACKER_PIXEL],
        ),
        (
            '<html><body><img height="1px" width="1px" src="https://t.example/p.gif"></body></html>',
            [MSG_EXTRACT_TRACKER_PIXEL],
        ),
        (
            '<html><body><img style="width: 1px !important; height: 1px;" src="https://t.example/p.gif"></body></html>',
            [MSG_EXTRACT_TRACKER_PIXEL],
        ),
        (
            '<html><body><img width="800" height="1" style="width:1px!important;width:800px"></body></html>',
            [MSG_EXTRACT_TRACKER_PIXEL],
        ),
        (
            '<html><body><img style="width:1px;height:1px;width:800" src="https://t.example/p.gif"></body></html>',
            [MSG_EXTRACT_TRACKER_PIXEL],
        ),
        (
            '<html><body><img src="https://t.example/p.gif" alt="tracking pixel"></body></html>',
            [MSG_EXTRACT_TRACKER_PIXEL],
        ),
        (
            '<html><body><img src="https://t.example/p.gif" alt="1x1 tracking pixel"></body></html>',
            [MSG_EXTRACT_TRACKER_PIXEL],
        ),
        (
            '<html><body><img src="https://t.example/p.gif" alt="1x1 transparent tracking pixel"></body></html>',
            [MSG_EXTRACT_TRACKER_PIXEL],
        ),
        (
            '<html><body><img src="https://t.example/p.gif" title="tracking pixel"></body></html>',
            [MSG_EXTRACT_TRACKER_PIXEL],
        ),
        ('<img width="1" height="1" alt="1x1 transparent gif">', [MSG_EXTRACT_TRACKER_PIXEL]),
        (
            '<html><head><title>Beacon</title></head><body><img width="1" height="1"></body></html>',
            [MSG_EXTRACT_NEAR_EMPTY, MSG_EXTRACT_TRACKER_PIXEL],
        ),
    ],
)
def test_html_image_only_tracking_pixel_receives_tracking_pixel_warning(html_body: str, expected: list[str]) -> None:
    assert junk(ExtractedDocument(url=ROOMS, content=html_body, format="html"), ROOMS) == expected


@pytest.mark.parametrize(
    "html_body",
    [
        '<html><body><img src="/hero.jpg" width="800" height="600"></body></html>',
        '<html><body><img src="/photo.jpg" width="1" height="1" style="width: 800px; height: 600px"></body></html>',
        '<html><body><img width="800" height="1" style="width:800px!important;width:1px"></body></html>',
        '<html><body><img width="1" height="1" style="width:1px!important;width:800px!important"></body></html>',
        '<html><body><img width="800" height="1" style="width:1"></body></html>',
        '<html><body><img width="800" height="1" style="width:1 px"></body></html>',
        '<html><body><img src="/photo.jpg" style="width:1;height:1"></body></html>',
        '<html><body><img width="1" height="1" style="width:auto"></body></html>',
        '<html><body><img width="1" height="1" style="width:50%"></body></html>',
        '<html><body><img width="1" height="1" style="width:2em"></body></html>',
        '<html><body><img src="/banner.jpg" width="100%" height="1"></body></html>',
        '<html><body><img src="/logo.png" alt="Transparent image of our company logo"></body></html>',
        '<html><body><img src="/logo.png" alt="Transparent image"></body></html>',
        '<html><body><img src="/diagram.png" alt="Tracking pixel architecture diagram"></body></html>',
        '<html><body><img src="/diagram.png" alt="1x1 tracking pixel diagram"></body></html>',
        '<html><body><img src="/logo.png" alt="Company logo" title="tracking pixel"></body></html>',
        '<html><body><img src="/diagram.png" width="800" height="600" alt="tracking pixel diagram"></body></html>',
        '<html><body><img src="/divider.png" width="600" height="1"></body></html>',
        '<html><body><img src="/bar.png" width="1" height="400"></body></html>',
        (
            '<html><body><img src="/hero.jpg" width="800" height="600">'
            '<img src="/p.gif" width="1" height="1"></body></html>'
        ),
        '<html><body><svg width="200" height="200"></svg><img src="/p.gif" width="1" height="1"></body></html>',
        '<html><body><img src="/photo.jpg" alt="Sunset over lake"></body></html>',
        (
            '<html><head><script src="/app.js"></script></head>'
            '<body><div id="root"></div><noscript><img width="1" height="1"></noscript></body></html>'
        ),
        f'<html><body><p>{TEXT}</p><img width="1" height="1" alt="tracking pixel"></body></html>',
        (
            f"<html><body><article><p>{TEXT * 2} It loads a tracking pixel. {TEXT}</p>"
            '<img width="1" height="1" alt="tracking pixel"></article></body></html>'
        ),
    ],
)
def test_html_ordinary_images_and_real_pages_are_not_classified_as_tracking_pixels(html_body: str) -> None:
    assert junk(ExtractedDocument(url=ROOMS, content=html_body, format="html"), ROOMS) == []


def test_explicit_provider_preserves_html_tracking_pixel_page_and_warning() -> None:
    provider = _serving("explicit", HTML_PIXEL, fmt="html")()
    try:
        response = provider.extract(ExtractRequest(urls=[ROOMS], format="html"))
    finally:
        provider.close()

    assert response.failures == []
    assert [(doc.content, doc.warnings) for doc in response.documents] == [(HTML_PIXEL, [MSG_EXTRACT_TRACKER_PIXEL])]


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
def test_auto_fails_over_from_html_tracking_pixel_to_next_backend(registered: list[str], asynchronous: bool) -> None:
    auto = _chain(registered, _serving("first", HTML_PIXEL, fmt="html"), _serving("second", HTML_PAGE, fmt="html"))
    request = ExtractRequest(urls=[ROOMS], format="html")
    try:
        response = asyncio.run(auto.aextract(request)) if asynchronous else auto.extract(request)
    finally:
        auto.close()

    assert [document.content for document in response.documents] == [HTML_PAGE]
    assert response.failures == []


def test_auto_retains_failure_when_no_backend_replaces_html_tracking_pixel(registered: list[str]) -> None:
    with pytest.raises(ExtractFailedError) as raised:
        _extract(
            registered,
            _serving("first", HTML_PIXEL, fmt="html"),
            _serving("second", HTML_PIXEL, fmt="html"),
            fmt="html",
        )
    assert f"[first] {MSG_EXTRACT_TRACKER_PIXEL}; then [second] {MSG_EXTRACT_TRACKER_PIXEL}" in str(raised.value)

    response = _extract(
        registered,
        _serving("first", {ROOMS: HTML_PAGE, OTHER: HTML_PIXEL}, fmt="html"),
        _serving("second", {OTHER: HTML_PIXEL}, fmt="html"),
        urls=[ROOMS, OTHER],
        fmt="html",
    )
    assert [doc.url for doc in response.documents] == [ROOMS]
    assert len(response.failures) == 1
    assert isinstance(response.failures[0], ExtractFailure)
    assert response.failures[0].url == OTHER
    assert MSG_EXTRACT_TRACKER_PIXEL in response.failures[0].error


@pytest.mark.parametrize(("length", "flagged"), [(1999, True), (2000, False)])
def test_html_tracking_pixel_check_stops_at_raw_length_limit(length: int, flagged: bool) -> None:
    prefix, suffix = "<html><body>", '<img width="1" height="1"></body></html>'
    html_body = prefix + " " * (length - len(prefix) - len(suffix)) + suffix
    warnings = junk(ExtractedDocument(url=ROOMS, content=html_body, format="html"), ROOMS)
    assert (MSG_EXTRACT_TRACKER_PIXEL in warnings) is flagged
