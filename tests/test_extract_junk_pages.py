"""A near-empty page, a tracking pixel or another site's page: flagged everywhere; `auto` fails over the last two."""

from __future__ import annotations

import asyncio

import pytest

from tests.test_auto_extract_retry import TEXT, _chain, _member, registered
from web_router.constants_extract import MSG_EXTRACT_NEAR_EMPTY, MSG_EXTRACT_OFF_SITE, MSG_EXTRACT_TRACKER_PIXEL
from web_router.exceptions import ProviderError
from web_router.exceptions_typed import ExtractFailedError
from web_router.providers._error_pages import junk, off_site, split_error_pages
from web_router.providers.base import ExtractProvider
from web_router.types import ExtractedDocument, ExtractFailure, ExtractFormat, ExtractRequest, ExtractResponse

__all__ = ["registered"]

ROOMS = "https://www.rentals.example/rooms/42"
OTHER = "https://www.rentals.example/rooms/99"
PIXEL = "A 1x1 image, likely be a tacker probe"
HTML_PIXEL = '<html><body><img width="1" height="1" alt="tracking pixel"></body></html>'
HTML_PAGE = f"<html><body><article><p>{TEXT}</p></article></body></html>"
SHORT = "Hello."


@pytest.mark.parametrize(
    ("content", "url", "warnings"),
    [
        (PIXEL, ROOMS, [MSG_EXTRACT_NEAR_EMPTY, MSG_EXTRACT_TRACKER_PIXEL]),
        (f"{TEXT * 2} It loads a tracking pixel. {TEXT}", ROOMS, []),
        (TEXT, "https://ad.doubleclick.net/pixel?id=1", [MSG_EXTRACT_OFF_SITE]),
        (TEXT, "https://www.rentals.co.uk/rooms/42", []),
        (TEXT, "https://news.rentals.example/story", []),
        (TEXT, "https://blog.x.co/story", [MSG_EXTRACT_OFF_SITE]),
    ],
)
def test_a_junk_page_is_told_by_its_text_and_where_it_landed(content: str, url: str, warnings: list[str]) -> None:
    assert junk(ExtractedDocument(url=url, content=content), ROOMS) == warnings


def test_a_link_shortener_landing_elsewhere_is_not_off_site() -> None:
    assert junk(ExtractedDocument(url="https://example.org/story", content=TEXT), "https://bit.ly/abc") == []


def test_a_subdomain_of_a_short_name_under_a_country_code_is_the_same_site() -> None:
    assert junk(ExtractedDocument(url="https://blog.bar.co/story", content=TEXT), "https://www.bar.co/") == []


@pytest.mark.parametrize("reverse", [False, True])
def test_a_www_redirect_of_a_government_domain_stays_on_site(reverse: bool) -> None:
    asked, landed = "https://gov.uk/browse", "https://www.gov.uk/browse"
    assert not off_site(landed, asked) if reverse else not off_site(asked, landed)


def test_every_backend_keeps_a_page_on_another_site_with_a_warning() -> None:
    kept, failures = split_error_pages([ExtractedDocument(url="https://ads.example.net/x", content=TEXT)], [ROOMS])

    assert failures == []
    assert kept[0].warnings == [MSG_EXTRACT_OFF_SITE]


def _serving(
    name: str,
    content: str | dict[str, str],
    *,
    raises: bool = False,
    landed: str | None = None,
    status_code: int | None = None,
    fmt: ExtractFormat = "markdown",
) -> type[ExtractProvider]:
    """A backend that answers each URL with ``content``, or with ``content[url]`` when it maps URLs to pages."""

    class Serving(_member(name)):  # type: ignore[misc]
        supported_formats = frozenset({"markdown", "html", "text"})

        def _respond(self, urls: list[str]) -> ExtractResponse:
            type(self).calls.append(list(urls))
            if raises:
                raise ProviderError(name, "unavailable")
            return ExtractResponse(
                provider=name,
                documents=[
                    ExtractedDocument(
                        url=landed or u,
                        content=content if isinstance(content, str) else content[u],
                        format=fmt,
                        status_code=status_code,
                    )
                    for u in urls
                ],
            )

    return Serving


def _extract(
    registered: list[str],
    *members: type[ExtractProvider],
    urls: list[str] | None = None,
    fmt: ExtractFormat | None = None,
) -> ExtractResponse:
    auto = _chain(registered, *members)
    try:
        return auto.extract(ExtractRequest(urls=urls or [ROOMS], format=fmt))
    finally:
        auto.close()


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
def test_auto_keeps_a_near_empty_page_without_asking_the_next_backend(
    registered: list[str], asynchronous: bool
) -> None:
    second = _serving("second", TEXT)
    auto = _chain(registered, _serving("first", SHORT), second)
    request = ExtractRequest(urls=[ROOMS])
    try:
        response = asyncio.run(auto.aextract(request)) if asynchronous else auto.extract(request)
    finally:
        auto.close()

    assert [(document.content, document.warnings) for document in response.documents] == [
        (SHORT, [MSG_EXTRACT_NEAR_EMPTY])
    ]
    assert response.failures == []
    assert second.calls == [], "a near-empty page is not sent on down the chain"


def test_a_tracking_pixel_fails_over_and_stays_failed_at_the_end_of_the_chain(registered: list[str]) -> None:
    with pytest.raises(ExtractFailedError) as raised:
        _extract(registered, _serving("first", PIXEL), _serving("second", PIXEL))

    assert f"[first] {MSG_EXTRACT_TRACKER_PIXEL}; then [second] {MSG_EXTRACT_TRACKER_PIXEL}" in str(raised.value)


def test_async_auto_reads_a_tracking_pixel_url_on_the_next_backend(registered: list[str]) -> None:
    auto = _chain(registered, _serving("first", PIXEL), _serving("second", TEXT))
    try:
        response = asyncio.run(auto.aextract(ExtractRequest(urls=[ROOMS])))
    finally:
        auto.close()

    assert [document.content for document in response.documents] == [TEXT]
    assert response.failures == []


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
        (f'<html><body><p>{TEXT}</p><img width="1" height="1" alt="tracking pixel"></body></html>'),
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
