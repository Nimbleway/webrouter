"""Diffbot search and extract provider tests.

The payloads below are trimmed from live responses of 2026-12-11: a search for
``diffbot knowledge graph``, and Analyze's answers for ``https://example.com/``
with ``mode=llm`` and for a Wikipedia article without it. Also seen live: a
``size`` above 400 answers with 400 results, Analyze answers 401 to the token in
an ``Authorization`` header, and a page it cannot fetch is a 200 carrying
``errorCode``.
"""

from __future__ import annotations

import logging
import os
import traceback

import httpx
import pytest

from web_router import WebRouter
from web_router.exceptions import (
    ConfigurationError,
    ProviderError,
    UnsupportedFormatError,
    UnsupportedParameterError,
)
from web_router.exceptions_typed import ExtractFailedError
from web_router.providers.diffbot import DiffbotProvider
from web_router.providers.diffbot_extract import DiffbotExtractProvider
from web_router.types import ExtractRequest, SearchRequest

SEARCHED = {
    "query": ["diffbot knowledge graph"],
    "search_results": [
        {
            "score": 0.992,
            "pageUrl": "https://www.diffbot.com/products/knowledge-graph",
            "title": "Knowledge Graph | Diffbot",
            "content": "# Knowledge Graph\n\nAccess a graph database of over 10 billion entities.",
        },
        {
            "score": 0.847,
            "pageUrl": "https://github.com/diffbot",
            "title": "Diffbot",
            "date": "Thu, 12 Mar 2026 00:00:00 GMT",
            "content": "Diffbot has 59 repositories available.",
        },
    ],
    "timeMs": 154,
}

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


# -- Search ------------------------------------------------------------------


def test_the_query_is_sent_as_a_list_and_max_results_as_size() -> None:
    provider = DiffbotProvider(**KEY)
    assert provider._build_payload(SearchRequest(query="q")) == {"text": ["q"]}
    assert provider._build_payload(SearchRequest(query="q", max_results=4)) == {"text": ["q"], "size": 4}


def test_a_search_is_a_post_with_the_token_as_a_bearer() -> None:
    sent: list[httpx.Request] = []
    provider = DiffbotProvider(
        **KEY, transport=httpx.MockTransport(lambda r: sent.append(r) or httpx.Response(200, json=SEARCHED))
    )

    response = provider.search(SearchRequest(query="q"))

    assert (sent[0].method, sent[0].url.host, sent[0].url.path) == ("POST", "llm.diffbot.com", "/api/v1/web_search")
    assert sent[0].headers["authorization"] == "Bearer test-token"
    assert len(response.results) == 2


@pytest.mark.parametrize(
    "option",
    [
        {"include_domains": ["a.com"]},
        {"exclude_domains": ["b.com"]},
        {"recency": "week"},
        {"country": "US"},
        {"locale": "en"},
        {"search_depth": "lite"},
        {"effort": "low"},
    ],
)
def test_an_unmapped_search_option_is_refused_rather_than_dropped(option: dict) -> None:
    with pytest.raises(UnsupportedParameterError, match=next(iter(option))):
        DiffbotProvider(**KEY).validate(SearchRequest(query="q", **option))


def test_results_map_and_nothing_is_invented() -> None:
    response = DiffbotProvider(**KEY)._to_response(SearchRequest(query="q"), SEARCHED)
    first, second = response.results

    assert response.provider == "diffbot" and response.raw == SEARCHED
    assert first.url == "https://www.diffbot.com/products/knowledge-graph"
    assert first.title == "Knowledge Graph | Diffbot"
    assert first.description == first.content == SEARCHED["search_results"][0]["content"]
    assert (first.score, first.published_date, first.extra) == (0.992, None, {})
    assert second.published_date == "Thu, 12 Mar 2026 00:00:00 GMT"


@pytest.mark.parametrize("body", [{}, {"code": 500, "message": "error"}, {"search_results": None}])
def test_a_reply_without_a_results_list_is_an_error_not_an_empty_search(body: dict) -> None:
    provider = DiffbotProvider(**KEY, transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body)))
    with pytest.raises(ProviderError, match="search_results"):
        provider.search(SearchRequest(query="q"))


def test_an_empty_results_list_is_a_search_that_found_nothing() -> None:
    assert DiffbotProvider(**KEY)._to_response(SearchRequest(query="q"), {"search_results": []}).results == []


# -- Extract -----------------------------------------------------------------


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


# -- Live --------------------------------------------------------------------

_LIVE = pytest.mark.skipif(not os.getenv("DIFFBOT_API_TOKEN"), reason="DIFFBOT_API_TOKEN not set")


@pytest.mark.integration
@_LIVE
def test_live_search_returns_results() -> None:
    response = DiffbotProvider().search(SearchRequest(query="python asyncio tutorial", max_results=3))
    assert 0 < len(response.results) <= 3
    assert all(result.url.startswith("http") and result.content for result in response.results)


@pytest.mark.integration
@_LIVE
def test_live_extract_returns_markdown_and_an_articles_text() -> None:
    article = "https://en.wikipedia.org/wiki/Knowledge_graph"
    with WebRouter("diffbot") as router:
        markdown = router.extract(article).documents[0]
        text = router.extract(article, format="text").documents[0]

    assert markdown.format == "markdown" and "](" in markdown.content
    assert text.format == "text" and "knowledge graph" in text.content.lower()
