"""Diffbot extract provider tests.

The payloads below are trimmed from live responses of 2026-12-11: Analyze's
answers for ``https://example.com/`` with ``mode=llm`` and for a Wikipedia
article without it. Also seen live: Analyze answers 401 to the token in an
``Authorization`` header, and a page it cannot fetch is a 200 carrying
``errorCode``.
"""

from __future__ import annotations

import logging
import os
import traceback

import httpx
import pytest

from web_router import WebRouter
from web_router.exceptions import ConfigurationError, ProviderError, UnsupportedFormatError
from web_router.exceptions_typed import ExtractFailedError
from web_router.providers.diffbot_extract import DiffbotExtractProvider
from web_router.types import ExtractRequest

MARKDOWN_PAGE = {
    "request": {"options": ["mode=llm"], "pageUrl": "https://example.com/", "api": "analyze", "version": 3},
    "humanLanguage": "en",
    "objects": [
        {
            "pageUrl": "https://example.com/",
            "type": "other",
            "title": "Example Domain",
            "content": "Example Domain \n\nThis domain is for use in documentation examples. [Learn more](https://iana.org/help/example-domains)",
        }
    ],
    "type": "other",
    "title": "Example Domain",
}

ARTICLE_PAGE = {
    "request": {"pageUrl": "https://en.wikipedia.org/wiki/Knowledge_graph", "api": "analyze", "version": 3},
    "objects": [
        {
            "type": "article",
            "title": "Knowledge graph",
            "pageUrl": "https://en.wikipedia.org/wiki/Knowledge_graph",
            "siteName": "Wikimedia Foundation, Inc.",
            "html": "<p>In knowledge representation and reasoning, a knowledge graph is a knowledge base.</p>",
            "text": "In knowledge representation and reasoning, a knowledge graph is a knowledge base.",
        }
    ],
    "type": "article",
}

LIST_PAGE = {"objects": [{"type": "list", "title": "Hacker News", "pageUrl": "https://news.ycombinator.com/"}]}

UNFETCHED = {"errorCode": 404, "error": "Could not download page (404)"}

PAGE = "https://example.com/"

KEY = {"api_key": "test-token"}


def _extractor(body: dict, sent: list[httpx.Request] | None = None) -> DiffbotExtractProvider:
    def handle(request: httpx.Request) -> httpx.Response:
        if sent is not None:
            sent.append(request)
        return httpx.Response(200, json=body)

    return DiffbotExtractProvider(**KEY, transport=httpx.MockTransport(handle))


def test_markdown_is_mode_llm_and_text_is_analyze_without_it() -> None:
    provider = DiffbotExtractProvider(**KEY)
    fixed = {"url": PAGE, "useProxy": "none"}
    assert provider._build_payload(ExtractRequest(urls=[PAGE]), [PAGE]) == {**fixed, "mode": "llm"}
    assert provider._build_payload(ExtractRequest(urls=[PAGE], format="text"), [PAGE]) == fixed


def test_a_caller_can_hand_the_choice_of_proxy_back_to_diffbot() -> None:
    sent: list[httpx.Request] = []
    request = ExtractRequest(urls=[PAGE], provider_options={"useProxy": None})

    _extractor(MARKDOWN_PAGE, sent).extract(request)

    assert "useProxy" not in sent[0].url.params


def test_the_token_travels_in_the_query_and_in_no_header() -> None:
    sent: list[httpx.Request] = []

    _extractor(MARKDOWN_PAGE, sent).extract(ExtractRequest(urls=[PAGE]))

    assert (sent[0].method, sent[0].url.host, sent[0].url.path) == ("GET", "api.diffbot.com", "/v3/analyze")
    assert dict(sent[0].url.params) == {"token": "test-token", "url": PAGE, "useProxy": "none", "mode": "llm"}
    assert "authorization" not in sent[0].headers


def _shown(error: BaseException) -> str:
    """Everything a failure exposes: its traceback, and the URL of each request its chain still holds."""
    held, link = [], error
    while link is not None:
        held += [str(getattr(link, name).url) for name in ("request", "_request") if getattr(link, name, None)]
        link = getattr(link, "original", None) or link.__cause__
    return "".join(traceback.format_exception(error)) + "".join(held)


@pytest.mark.parametrize("status", [302, 429, 500])
def test_an_http_error_and_its_traceback_never_show_the_token(status: int) -> None:
    reply = httpx.Response(status, text="slow", headers={"location": "https://elsewhere.example/"})
    provider = DiffbotExtractProvider(**KEY, transport=httpx.MockTransport(lambda r: reply))

    with pytest.raises(ProviderError) as caught:
        provider.extract(ExtractRequest(urls=[PAGE]))

    assert caught.value.status_code == status
    assert "test-token" not in _shown(caught.value)


async def test_a_connection_failure_never_shows_the_token() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    provider = DiffbotExtractProvider(**KEY, transport=httpx.MockTransport(refuse))
    with pytest.raises(ProviderError) as caught:
        provider.extract(ExtractRequest(urls=[PAGE]))
    with pytest.raises(ProviderError) as caught_async:
        await provider.aextract(ExtractRequest(urls=[PAGE]))

    assert "test-token" not in _shown(caught.value) + _shown(caught_async.value)


def test_the_request_httpx_logs_has_the_token_masked(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="httpx"):
        _extractor(MARKDOWN_PAGE).extract(ExtractRequest(urls=[PAGE]))

    (line,) = [record.getMessage() for record in caplog.records if record.name == "httpx"]
    assert "token=%2A%2A%2A" in line or "token=***" in line
    assert "test-token" not in line


def test_redirects_stay_refused_though_the_token_is_not_a_header() -> None:
    with pytest.raises(ConfigurationError):
        DiffbotExtractProvider(**KEY, follow_redirects=True)


def test_a_page_comes_back_as_markdown_by_default() -> None:
    response = _extractor(MARKDOWN_PAGE).extract(ExtractRequest(urls=[PAGE]))
    (document,) = response.documents

    assert (document.url, document.title, document.format) == (PAGE, "Example Domain", "markdown")
    assert document.content == MARKDOWN_PAGE["objects"][0]["content"]
    assert document.extra == {"type": "other"}
    assert response.raw == [MARKDOWN_PAGE]


def test_text_is_the_classified_pages_own_text() -> None:
    url = "https://en.wikipedia.org/wiki/Knowledge_graph"
    (document,) = _extractor(ARTICLE_PAGE).extract(ExtractRequest(urls=[url], format="text")).documents

    assert (document.format, document.content) == ("text", ARTICLE_PAGE["objects"][0]["text"])
    assert document.extra["siteName"] == "Wikimedia Foundation, Inc." and "text" not in document.extra


def test_a_page_type_with_no_text_is_a_failure_naming_the_type() -> None:
    url = "https://news.ycombinator.com/"
    response = DiffbotExtractProvider(**KEY)._to_response(ExtractRequest(urls=[url], format="text"), [url], LIST_PAGE)

    assert not response.documents
    assert (response.failures[0].url, "'list'" in response.failures[0].error) == (url, True)


@pytest.mark.parametrize("body", [UNFETCHED, {"objects": []}])
def test_a_page_diffbot_could_not_fetch_is_a_failure_not_an_empty_document(body: dict) -> None:
    response = DiffbotExtractProvider(**KEY)._to_response(ExtractRequest(urls=[PAGE]), [PAGE], body)

    assert not response.documents and response.failures[0].url == PAGE
    assert response.failures[0].error


def test_when_no_url_could_be_read_the_call_raises_with_diffbots_reason() -> None:
    with pytest.raises(ExtractFailedError, match="Could not download page"):
        _extractor(UNFETCHED).extract(ExtractRequest(urls=[PAGE]))


def test_html_is_refused() -> None:
    with pytest.raises(UnsupportedFormatError):
        DiffbotExtractProvider(**KEY).extract(ExtractRequest(urls=[PAGE], format="html"))


_LIVE = pytest.mark.skipif(not os.getenv("DIFFBOT_API_TOKEN"), reason="DIFFBOT_API_TOKEN not set")


@pytest.mark.integration
@_LIVE
def test_live_extract_returns_markdown_and_an_articles_text() -> None:
    article = "https://en.wikipedia.org/wiki/Knowledge_graph"
    with WebRouter("diffbot") as router:
        markdown = router.extract(article).documents[0]
        text = router.extract(article, format="text").documents[0]

    assert markdown.format == "markdown" and "](" in markdown.content
    assert text.format == "text" and "knowledge graph" in text.content.lower()
