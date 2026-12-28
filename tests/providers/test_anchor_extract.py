"""Anchor extract provider tests, over the Web Unlocker.

The mapping was checked live on 2026-12-28, by the integration tests at the end
and the extract checks in ``tests/test_integration_surface.py``. A fetch answers
with the page itself and its ``Content-Type``, not with JSON, which is what the
recorded answers below are.
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx
import pytest

from web_router import ExtractFailedError, WebRouter
from web_router.constants_anchor import ANCHOR_EXTRACT_TIMEOUT
from web_router.exceptions import UnsupportedFormatError
from web_router.providers.anchor_extract import AnchorExtractProvider
from web_router.types import ExtractRequest

KEY = "test-key"
URL = "https://example.com"
UNREACHABLE = "https://not-a-real-domain-zzz9.invalid"
PAGE = "<!DOCTYPE html><html><head><title>Example Domain</title></head><body><h1>Example Domain</h1></body></html>"
HTML = "text/html; charset=utf-8"

RENDERED = "https://quotes.toscrape.com/js/"
"""A page whose ten quotes are written by its JavaScript: the source it is served as holds none of these elements."""
QUOTE = '<div class="quote"'
CHALLENGED = "https://cookiesfordays.com/halloween-sugar-cookies"
"""Behind a Cloudflare challenge, as in ``test_anchor_browser.py``: a client it turns away gets "Just a moment..."."""
PDF = "https://www.w3.org/WAI/ER/tests/xhtml/testfiles/resources/pdf/dummy.pdf"


class _Unlocker:
    """A recorded Web Unlocker: answers each fetch with a body and its type, and remembers what it was sent."""

    def __init__(self, content_type: str | None = HTML, body: bytes = PAGE.encode()) -> None:
        self.calls: list[tuple[str, str, dict[str, Any]]] = []
        self.headers: list[httpx.Headers] = []
        self.content_type = content_type
        self.body = body

    def __call__(self, request: httpx.Request) -> httpx.Response:
        sent = json.loads(request.content)
        self.calls.append((request.method, request.url.path, sent))
        self.headers.append(request.headers)
        if sent["url"] == UNREACHABLE:
            return httpx.Response(422, json={"error": "Could not resolve host"})
        headers = {"content-type": self.content_type} if self.content_type else {}
        return httpx.Response(200, content=self.body, headers=headers)


def _provider(api: _Unlocker, monkeypatch: pytest.MonkeyPatch) -> AnchorExtractProvider:
    monkeypatch.setenv("ANCHOR_API_KEY", KEY)
    return AnchorExtractProvider(transport=httpx.MockTransport(api))


def test_the_rendered_page_comes_back_as_html_labelled_with_the_url_asked_for(monkeypatch: pytest.MonkeyPatch) -> None:
    api = _Unlocker()

    response = _provider(api, monkeypatch).extract(ExtractRequest(urls=[URL]))

    assert response.provider == "anchor"
    assert response.failures == []
    document = response.documents[0]
    assert document.url == URL, "the unlocker does not echo the URL; the one asked for labels the document"
    assert document.content == PAGE
    assert document.format == "html", "markdown is the default elsewhere; the unlocker returns HTML alone"
    assert document.status_code is None, "Anchor reports no status for the page, and none is made up"
    assert response.raw == [{"content": PAGE, "content_type": HTML}]
    assert api.calls == [("POST", "/v1/tools/fetch/webpage", {"url": URL})], "the URL and nothing else"
    assert api.headers[0]["anchor-api-key"] == KEY, "the key goes in Anchor's own header"
    assert "authorization" not in api.headers[0]


@pytest.mark.parametrize("body_format", ["markdown", "text"])
def test_a_format_the_unlocker_cannot_return_is_refused_before_a_fetch_is_billed(
    monkeypatch: pytest.MonkeyPatch, body_format: str
) -> None:
    api = _Unlocker()

    with pytest.raises(UnsupportedFormatError, match=body_format):
        _provider(api, monkeypatch).extract(ExtractRequest(urls=[URL], format=body_format))  # type: ignore[arg-type]

    assert api.calls == []


@pytest.mark.parametrize(
    ("content_type", "named"),
    [
        ("application/pdf", "application/pdf"),
        ("application/json", "application/json"),
        ("text/plain;charset=utf-8", "text/plain"),
        ("text/htmlish", "text/htmlish"),
        (None, "no content type"),
    ],
    ids=["pdf", "json", "plain-text", "starts-like-html", "untyped"],
)
def test_a_body_that_is_not_a_page_is_a_failure_naming_its_type(
    monkeypatch: pytest.MonkeyPatch, content_type: str | None, named: str
) -> None:
    """The unlocker passes other content through as served; labelling it ``html`` would misdescribe it."""
    api = _Unlocker(content_type, body=b"%PDF-1.4 \xe4\xfc\xf6\xdf")

    with pytest.raises(ExtractFailedError, match=named) as caught:
        _provider(api, monkeypatch).extract(ExtractRequest(urls=[URL]))

    failure = caught.value.url_failures[0]
    assert failure.url == URL
    assert "not an HTML page" in failure.error


@pytest.mark.parametrize("content_type", ["application/xhtml+xml", "Text/HTML; Charset=UTF-8"], ids=["xhtml", "case"])
def test_an_xhtml_page_and_a_media_type_in_another_case_are_pages(
    monkeypatch: pytest.MonkeyPatch, content_type: str
) -> None:
    api = _Unlocker(content_type)

    response = _provider(api, monkeypatch).extract(ExtractRequest(urls=[URL], format="html"))

    assert response.documents[0].content == PAGE


def test_a_page_anchor_could_not_reach_fails_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    """Anchor answers 422 for a host that does not resolve; the page beside it still comes back."""
    api = _Unlocker()

    response = _provider(api, monkeypatch).extract(ExtractRequest(urls=[URL, UNREACHABLE]))

    assert response.urls == [URL]
    assert [failure.url for failure in response.failures] == [UNREACHABLE]
    assert "Could not resolve host" in response.failures[0].error


def test_a_fetch_may_take_as_long_as_anchor_spends_on_a_challenge(monkeypatch: pytest.MonkeyPatch) -> None:
    """Anchor caps a fetch at about two minutes, so the default HTTP timeout would cut a solved challenge off."""
    monkeypatch.setenv("ANCHOR_API_KEY", KEY)

    assert AnchorExtractProvider()._client_kwargs["timeout"] == ANCHOR_EXTRACT_TIMEOUT >= 120
    assert AnchorExtractProvider(timeout=5)._client_kwargs["timeout"] == 5, "a caller's own timeout still wins"


def test_the_unlockers_own_option_reaches_it_through_provider_options(monkeypatch: pytest.MonkeyPatch) -> None:
    options = {"options": {"return_partial_on_timeout": False}}

    payload = _provider(_Unlocker(), monkeypatch)._build_payload(
        ExtractRequest(urls=[URL], provider_options=options), [URL]
    )

    assert payload == {"url": URL, **options}


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
def test_live_a_plain_a_rendered_and_a_challenged_page_come_back_as_html() -> None:
    """The rendered page holds what only its JavaScript writes, and the challenged one is the page, not a challenge."""
    with WebRouter("anchor") as router:
        response = router.extract([URL, RENDERED, CHALLENGED])

    assert response.failures == []
    plain, rendered, challenged = response.documents
    assert {document.format for document in response.documents} == {"html"}
    assert plain.title == "Example Domain"
    assert rendered.content.count(QUOTE) == 10
    assert challenged.title != "Just a moment..."
    assert "Halloween Sugar Cookies" in challenged.title


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
def test_live_a_host_that_does_not_resolve_is_a_failure_beside_the_page_that_came_back() -> None:
    with WebRouter("anchor") as router:
        response = router.extract([URL, UNREACHABLE])

    assert response.urls == [URL]
    assert [failure.url for failure in response.failures] == [UNREACHABLE]
    assert "422" in response.failures[0].error


@pytest.mark.integration
@pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set")
@pytest.mark.parametrize(
    ("url", "content_type"),
    [(PDF, "application/pdf"), ("https://httpbin.org/json", "application/json")],
    ids=["pdf", "json"],
)
def test_live_a_document_that_is_not_a_page_is_a_failure_naming_its_type(url: str, content_type: str) -> None:
    with WebRouter("anchor") as router, pytest.raises(ExtractFailedError, match=content_type):
        router.extract(url)
