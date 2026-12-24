"""You.com over MCP: the JSON-RPC envelope, the event stream, and keyless access."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from web_router import WebRouter
from web_router.exceptions import ProviderError, UnsupportedParameterError
from web_router.exceptions_typed import InvalidParameterError
from web_router.providers.you_mcp import YouMcpProvider
from web_router.types import SearchRequest


@pytest.fixture
def provider() -> YouMcpProvider:
    return YouMcpProvider()


def _sse(*messages: dict[str, Any]) -> httpx.Response:
    body = "".join(f"event: message\ndata: {json.dumps(m)}\n\n" for m in messages)
    return httpx.Response(200, text=body, request=httpx.Request("POST", "https://api.you.com/mcp/free"))


def _tool_result(payload: dict[str, Any]) -> dict[str, Any]:
    return {"result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}


def _unescaped(value: dict[str, Any]) -> str:
    """JSON as a server that writes non-ASCII as it is sends it, which a stream of ``json.dumps`` defaults never is."""
    return json.dumps(value, ensure_ascii=False)


def test_no_credential_is_required() -> None:
    """The point of this provider: it constructs with no key in the environment."""
    assert YouMcpProvider().api_key is None


def test_the_search_goes_to_the_keyless_endpoint() -> None:
    """The path alone picks the anonymous tier. ``/mcp?profile=free`` redirects, and the client follows no redirect."""
    urls: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        urls.append(str(request.url))
        return _sse(_tool_result({"results": {}}))

    YouMcpProvider(transport=httpx.MockTransport(answer)).search(SearchRequest(query="hi"))

    assert urls == ["https://api.you.com/mcp/free"]


def test_the_search_is_wrapped_in_a_jsonrpc_tool_call(provider: YouMcpProvider) -> None:
    body = provider._call_kwargs(SearchRequest(query="hi", max_results=3))["json"]

    assert body["method"] == "tools/call"
    assert body["params"]["name"] == "you-search"
    assert body["params"]["arguments"] == {"query": "hi", "count": 3}


@pytest.mark.parametrize("depth", ["fast", "deep"])
def test_a_depth_past_a_snippet_is_refused(provider: YouMcpProvider, depth: str) -> None:
    """The free endpoint ignores ``extraction`` and returns snippets, so no larger level is what it says."""
    with pytest.raises(UnsupportedParameterError, match="lite"):
        provider.search(SearchRequest(query="hi", search_depth=depth))


def test_lite_sends_no_extraction_and_cuts_the_snippets(provider: YouMcpProvider) -> None:
    request = SearchRequest(query="hi", search_depth="lite")
    hit = {"url": "https://a.com", "title": "A", "snippets": ["word " * 100, "word " * 100]}

    assert provider._build_payload(request) == {"query": "hi"}
    assert len(provider._to_response(request, {"results": {"web": [hit]}}).results[0].content) <= 500


@pytest.mark.parametrize(
    ("query", "excluded", "size"),
    [
        ("w" * 401, None, "401 characters and 1 words"),
        ("w" * 389, ["a.com"], "401 characters and 2 words"),
        (" ".join(["w"] * 51), None, "101 characters and 51 words"),
        (" ".join(["w"] * 50), ["a.com"], "111 characters and 51 words"),
    ],
    ids=["characters", "characters-with-exclusion", "words", "words-with-exclusion"],
)
def test_a_query_past_the_limit_is_refused_unsent(
    transport: httpx.MockTransport, sent: list[httpx.Request], query: str, excluded: list[str] | None, size: str
) -> None:
    with pytest.raises(ProviderError, match=size) as caught:
        YouMcpProvider(transport=transport).search(SearchRequest(query=query, exclude_domains=excluded))
    assert caught.value.kind == "bad_request" and not caught.value.retryable
    assert not sent


def test_auto_passes_over_you_mcp_when_exclusions_take_the_query_past_its_limit(
    transport: httpx.MockTransport, sent: list[httpx.Request], fake_provider: Any
) -> None:
    chain = [("you-mcp", {"transport": transport}), "fake"]
    router = WebRouter(provider_config={"auto": {"chain": {"search": chain}}})

    response = router.search("hi", exclude_domains=[f"site{i}.example.com" for i in range(20)])

    assert response.provider == "fake"
    assert not sent


def test_operators_the_tool_strips_do_not_count_toward_the_limit(provider: YouMcpProvider) -> None:
    query = "w" * (400 - len(" -site:a.com"))
    request = SearchRequest(query=query, exclude_domains=["a.com"], locale="en", country="us")

    assert provider._build_payload(request)["query"] == f"{query} -site:a.com lang:EN loc:US"
    fifty_words = " ".join(["w"] * 50)
    assert provider._build_payload(SearchRequest(query=fifty_words))["query"] == fifty_words
    indented = "a" + " " * 400 + "b"  # You.com counts a run of whitespace as one space
    assert provider._build_payload(SearchRequest(query=indented))["query"] == indented


def test_operators_typed_in_the_query_do_not_count_either(
    transport: httpx.MockTransport, sent: list[httpx.Request], provider: YouMcpProvider
) -> None:
    """You.com strips site:, lang: and loc: from the text it counts, whoever wrote them, and leaves any other form."""
    for operator in ("site:python.org", "SITE:python.org/doc", "lang:EN", "loc:zzzz", 'site:"a.com"'):
        query = f"{'w' * 400} {operator}"
        assert provider._build_payload(SearchRequest(query=query))["query"] == query
    for operator in ("-site:a.com", "+site:a.com", '"site:a.com"', '"b site:a.com"', '"b site:a.com', "(site:a.com)"):
        with pytest.raises(ProviderError, match="at most 400 characters"):
            YouMcpProvider(transport=transport).search(SearchRequest(query=f"{'w' * 398} {operator}"))
    assert not sent


def test_a_character_outside_the_bmp_counts_as_one(
    transport: httpx.MockTransport, sent: list[httpx.Request], provider: YouMcpProvider
) -> None:
    """Two UTF-16 units each, yet You.com answered 400 emoji and refused 401 as "401 characters"."""
    emoji = "\N{GRINNING FACE}"
    assert provider._build_payload(SearchRequest(query=emoji * 400))["query"] == emoji * 400
    with pytest.raises(ProviderError, match="401 characters"):
        YouMcpProvider(transport=transport).search(SearchRequest(query=emoji * 401))
    assert not sent


def test_the_query_measured_is_the_one_sent(
    transport: httpx.MockTransport, sent: list[httpx.Request], provider: YouMcpProvider
) -> None:
    """``provider_options`` may replace the query, so its size counts and the replaced one's does not."""
    shortened = SearchRequest(query="w" * 401, provider_options={"query": "hi"})
    assert provider._build_payload(shortened)["query"] == "hi"

    lengthened = SearchRequest(query="hi", provider_options={"query": "w" * 401})
    with pytest.raises(ProviderError, match="401 characters and 1 words") as caught:
        YouMcpProvider(transport=transport).search(lengthened)
    assert caught.value.kind == "bad_request" and not caught.value.retryable
    assert not sent


def test_a_vendor_option_the_endpoint_ignores_is_refused_unsent(
    transport: httpx.MockTransport, sent: list[httpx.Request]
) -> None:
    """The free endpoint answers as if it were not there, so a caller would get unmoderated results unawares."""
    options = {"safesearch": "strict", "offset": 1, "count": 3}
    with pytest.raises(InvalidParameterError, match="does not take offset, safesearch"):
        YouMcpProvider(transport=transport).search(SearchRequest(query="hi", provider_options=options))
    assert not sent


def test_auto_passes_over_you_mcp_for_a_vendor_option_it_ignores(
    transport: httpx.MockTransport, sent: list[httpx.Request], fake_provider: Any
) -> None:
    router = WebRouter(provider_config={"auto": {"chain": {"search": [("you-mcp", {"transport": transport}), "fake"]}}})

    assert router.search("hi", provider_options={"safesearch": "strict"}).provider == "fake"
    assert not sent


def test_the_vendor_options_the_endpoint_reads_are_sent(provider: YouMcpProvider) -> None:
    options = {"query": "bye", "count": 3, "freshness": "week"}
    request = SearchRequest(query="hi", provider_options=options)

    provider.validate(request)
    assert provider._build_payload(request) == options


def test_filters_go_inline_or_as_tool_arguments(provider: YouMcpProvider) -> None:
    """you-search has no argument for a country, a language or a domain: it reads each from the query."""
    request = SearchRequest(
        query="hi", include_domains=["a.com", "b.org"], locale="pt-BR", country="br", recency="month"
    )
    assert provider._build_payload(request) == {
        "query": "hi site:a.com site:b.org lang:PT-BR loc:BR",
        "freshness": "month",
    }
    assert provider._build_payload(SearchRequest(query="hi", exclude_domains=["b.com", "c.org"])) == {
        "query": "hi -site:b.com -site:c.org",
    }


def test_values_the_rest_api_refuses_are_refused_here_too(
    provider: YouMcpProvider, transport: httpx.MockTransport, sent: list[httpx.Request]
) -> None:
    """The tool drops an unknown loc: or lang: in silence, so the REST lists hold here, before anything is sent."""
    provider = YouMcpProvider(transport=transport)
    for request in (
        SearchRequest(query="hi", country="ZZ"),
        SearchRequest(query="hi", locale="pt"),
        SearchRequest(query="hi", include_domains=["a.com"], exclude_domains=["b.com"]),
        SearchRequest(query="hi", effort="max"),
    ):
        with pytest.raises(UnsupportedParameterError):
            provider.search(request)
    assert not sent


def test_the_payload_is_unwrapped_from_the_event_stream(provider: YouMcpProvider) -> None:
    payload = {"results": {"web": [{"url": "https://a.com", "title": "A", "description": "d"}]}}
    response = _sse(
        {"jsonrpc": "2.0", "method": "notifications/message", "params": {"level": "info", "data": "searching"}},
        _tool_result(payload),
    )

    assert provider._payload(response) == payload


def test_progress_notifications_do_not_masquerade_as_the_answer(provider: YouMcpProvider) -> None:
    """The stream carries log lines before the reply; only the reply has a result."""
    payload = {"results": {"web": []}}
    response = _sse(
        {"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": "one"}},
        {"jsonrpc": "2.0", "method": "notifications/message", "params": {"data": "two"}},
        _tool_result(payload),
    )

    assert provider._payload(response) == payload


@pytest.mark.parametrize("line_break", ["\u2028", "\u2029", "\x85"], ids=["U+2028", "U+2029", "U+0085"])
def test_a_unicode_line_break_in_a_result_does_not_cut_the_reply_in_two(
    provider: YouMcpProvider, line_break: str
) -> None:
    """JSON leaves these three unescaped, and Exa's and You.com's streams carry them as the page wrote them."""
    payload = {"results": {"web": [{"url": "https://a.com", "title": f"one{line_break}two", "description": "d"}]}}
    reply = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": _unescaped(payload)}]}}
    body = f"event: message\ndata: {_unescaped(reply)}\n\n"
    response = httpx.Response(200, text=body, request=httpx.Request("POST", "https://api.you.com/mcp/free"))

    assert provider._payload(response) == payload


@pytest.mark.parametrize("line_end", ["\n", "\r\n", "\r"], ids=["LF", "CRLF", "CR"])
def test_the_stream_is_read_whichever_line_ending_it_uses(provider: YouMcpProvider, line_end: str) -> None:
    payload = {"results": {"web": []}}
    body = f"event: message{line_end}data: {json.dumps(_tool_result(payload))}{line_end}{line_end}"
    response = httpx.Response(200, text=body, request=httpx.Request("POST", "https://api.you.com/mcp/free"))

    assert provider._payload(response) == payload


def test_a_tool_error_becomes_a_provider_error(provider: YouMcpProvider) -> None:
    """MCP reports a rejected call in a 200 body, so it has to be read, not inferred from status."""
    response = _sse({"result": {"isError": True, "content": [{"type": "text", "text": "Input validation error"}]}})

    with pytest.raises(ProviderError, match="Input validation error"):
        provider._payload(response)


@pytest.mark.parametrize("text", ["Rate limited by You.com API", "Free tier limit exceeded", "ThrottlingException"])
def test_a_quota_error_in_a_200_body_is_a_rate_limit(provider: YouMcpProvider, text: str) -> None:
    """You.com says its keyless quota ran out in the tool's text, so the kind comes from the text, as a 429's would."""
    response = _sse({"result": {"isError": True, "content": [{"type": "text", "text": text}]}})

    with pytest.raises(ProviderError) as raised:
        provider._payload(response)

    assert raised.value.kind == "rate_limit" and raised.value.retryable


def test_a_jsonrpc_error_becomes_a_provider_error(provider: YouMcpProvider) -> None:
    response = _sse({"jsonrpc": "2.0", "error": {"code": -32602, "message": "Invalid params"}})

    with pytest.raises(ProviderError, match="Invalid params"):
        provider._payload(response)


def test_a_stream_with_no_result_is_an_error_not_an_empty_response(provider: YouMcpProvider) -> None:
    with pytest.raises(ProviderError):
        provider._payload(_sse({"jsonrpc": "2.0", "method": "notifications/message", "params": {}}))


def test_structured_content_without_text_is_no_result(provider: YouMcpProvider) -> None:
    """Only AgentCore reads structuredContent; for the others it still means nothing to parse."""
    reply = {"jsonrpc": "2.0", "id": 1, "result": {"content": [], "structuredContent": {"results": []}}}

    with pytest.raises(ProviderError, match="no result payload"):
        provider._payload(_sse(reply))


def test_normalization_is_inherited_from_the_rest_provider(provider: YouMcpProvider) -> None:
    """Same payload shape as the REST API, so the mapping must not be duplicated."""
    payload = {
        "results": {
            "web": [
                {
                    "url": "https://a.com",
                    "title": "A",
                    "description": "a snippet",
                    "contents": {"highlights": ["one", "two"]},
                    "page_age": "2026-01-01",
                }
            ]
        }
    }

    response = provider._to_response(SearchRequest(query="hi"), payload)

    assert response.provider == "you-mcp"
    result = response.results[0]
    assert result.description == "a snippet"
    assert result.content == "one\n\ntwo"
    assert result.published_date == "2026-01-01"


@pytest.mark.integration
def test_live_keyless_search_returns_results() -> None:
    """No skipif: this endpoint needs no credential, which is the whole point."""
    with WebRouter("you-mcp") as router:
        response = router.search("nimbleway", max_results=3)

    assert response.results
    assert all(result.url for result in response.results)
    assert response.results[0].content


@pytest.mark.integration
def test_live_inline_operators_are_taken_out_of_the_query() -> None:
    """Look at raw metadata.query: site:, lang: and loc: must be gone from it, and every result on the site."""
    with WebRouter("you-mcp") as router:
        response = router.search(
            "asyncio tutorial", max_results=5, include_domains=["docs.python.org"], locale="en", country="US"
        )

    assert response.results
    assert all("docs.python.org" in result.url for result in response.results)
    assert response.raw["metadata"]["query"] == "asyncio tutorial"


@pytest.mark.integration
def test_live_several_excluded_sites_stay_out() -> None:
    """All three lead this query unfiltered."""
    excluded = ["realpython.com", "docs.python.org", "datacamp.com"]
    with WebRouter("you-mcp") as router:
        response = router.search("asyncio tutorial", max_results=10, exclude_domains=excluded)

    assert response.results
    assert not [result.url for result in response.results if any(site in result.url for site in excluded)]


_NO_RESULTS_HINT = 'No results for "{".\nIssue a new query - don\'t repeat this one. Widen with more common terms.'


def _empty_search_reply() -> httpx.Response:
    """What You.com sends for a search with no hits: the JSON object, then a plain-text hint in the same content."""
    payload = {"results": {}, "metadata": {"search_uuid": "abc", "query": "{"}}
    return _sse({"result": {"content": [{"type": "text", "text": json.dumps(payload) + _NO_RESULTS_HINT}]}})


def test_a_search_with_no_hits_is_an_empty_response_not_a_parse_error(provider: YouMcpProvider) -> None:
    """The hint after the JSON made ``json.loads`` raise "Extra data", so a query with no hits failed the call."""
    request = SearchRequest(query="{")

    response = provider._to_response(request, provider._payload(_empty_search_reply()))

    assert response.results == []
    assert response.request_id == "abc"


def test_a_hit_list_followed_by_text_is_still_read(provider: YouMcpProvider) -> None:
    payload = {"results": {"web": [{"url": "https://a.example", "title": "A"}]}}
    reply = _sse({"result": {"content": [{"type": "text", "text": json.dumps(payload) + "\nnote"}]}})

    response = provider._to_response(SearchRequest(query="a"), provider._payload(reply))

    assert [r.url for r in response.results] == ["https://a.example"]


@pytest.mark.parametrize("text", ["No results at all.", "[1, 2]", '"a string"'])
def test_text_that_is_not_a_json_object_is_still_no_result(provider: YouMcpProvider, text: str) -> None:
    reply = _sse({"result": {"content": [{"type": "text", "text": text}]}})

    with pytest.raises(ProviderError, match="no result payload"):
        provider._payload(reply)
