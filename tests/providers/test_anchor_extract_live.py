"""Anchor's Web Unlocker checked live: what comes back for a page, a host that does not resolve, and a file.

Checked on 2026-12-28, and the kept bodies on 2026-12-29. Every test skips without ``ANCHOR_API_KEY``.
"""

from __future__ import annotations

import base64
import os

import pytest

from web_router import WebRouter

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.getenv("ANCHOR_API_KEY"), reason="ANCHOR_API_KEY not set"),
]

URL = "https://example.com"
UNREACHABLE = "https://not-a-real-domain-zzz9.invalid"
RENDERED = "https://quotes.toscrape.com/js/"
"""A page whose ten quotes are written by its JavaScript: the source it is served as holds none of these elements."""
QUOTE = '<div class="quote"'
CHALLENGED = "https://cookiesfordays.com/halloween-sugar-cookies"
"""Behind a Cloudflare challenge, as in ``test_anchor_browser.py``: a client it turns away gets "Just a moment..."."""
PDF = "https://www.w3.org/WAI/ER/tests/xhtml/testfiles/resources/pdf/dummy.pdf"
JSON_DOCUMENT = "https://httpbin.org/json"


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


def test_live_a_host_that_does_not_resolve_is_a_failure_beside_the_page_that_came_back() -> None:
    with WebRouter("anchor") as router:
        response = router.extract([URL, UNREACHABLE])

    assert response.urls == [URL]
    assert [failure.url for failure in response.failures] == [UNREACHABLE]
    assert "422" in response.failures[0].error


def test_live_a_pdf_and_a_json_document_are_failures_whose_bodies_raw_still_holds() -> None:
    """Beside a page in one call: each is a failure naming its type, the PDF kept as Base64 and the JSON as text."""
    with WebRouter("anchor") as router:
        response = router.extract([URL, PDF, JSON_DOCUMENT])

    assert response.urls == [URL]
    errors = {failure.url: failure.error for failure in response.failures}
    assert "application/pdf" in errors[PDF]
    assert "application/json" in errors[JSON_DOCUMENT]
    kept = {payload["content_type"].partition(";")[0]: payload for payload in response.raw}
    assert kept["application/pdf"]["encoding"] == "base64"
    assert base64.b64decode(kept["application/pdf"]["content"]).startswith(b"%PDF")
    assert "slideshow" in kept["application/json"]["content"]
