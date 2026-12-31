"""You.com over MCP: the query size it takes, and the vendor options its free endpoint reads."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from web_router import WebRouter
from web_router.exceptions import ProviderError, UnsupportedParameterError
from web_router.providers.you_mcp import YouMcpProvider
from web_router.types import SearchRequest


@pytest.fixture
def provider() -> YouMcpProvider:
    return YouMcpProvider()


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
    after_phrase = f'"coffee beans"{" " * 400}roast'  # the phrase ends at its quote, and so does counting each space
    assert provider._build_payload(SearchRequest(query=after_phrase))["query"] == after_phrase
    mid_query = f"{'w' * 199} site:a.com {'w' * 200}"  # 400 with the operator and its spaces as one space
    assert provider._build_payload(SearchRequest(query=mid_query))["query"] == mid_query


@pytest.mark.parametrize(
    ("fits", "over", "size"),
    [
        (f'"coffee{" " * 387}beans"', f'"coffee{" " * 388}beans"', "401 characters and 2 words"),
        (f'"coffee{" " * 388}beans', f'"coffee{" " * 389}beans', "401 characters and 2 words"),
        (f'"{" ".join(["w"] * 50)}"', f'"{" ".join(["w"] * 51)}"', "103 characters and 51 words"),
        (f'"site:a.com{" w" * 49}"', f'"site:a.com{" w" * 50}"', "112 characters and 51 words"),
    ],
    ids=["spaces", "spaces-unclosed", "words", "words-with-operator"],
)
def test_spaces_inside_a_quoted_phrase_count(fits: str, over: str, size: str) -> None:
    """You.com counts a phrase as written, closed or not, with the operators it strips elsewhere."""
    sent: list[httpx.Request] = []
    reply = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": "{}"}]}}
    transport = httpx.MockTransport(lambda request: sent.append(request) or httpx.Response(200, json=reply))
    provider = YouMcpProvider(transport=transport)

    provider.search(SearchRequest(query=fits))
    assert len(sent) == 1

    with pytest.raises(ProviderError, match=size) as caught:
        provider.search(SearchRequest(query=over))
    assert caught.value.kind == "bad_request" and not caught.value.retryable
    assert len(sent) == 1


def test_operators_typed_in_the_query_do_not_count_either(
    transport: httpx.MockTransport, sent: list[httpx.Request], provider: YouMcpProvider
) -> None:
    """You.com strips site:, lang: and loc: from the text it counts, whoever wrote them, and leaves any other form."""
    for operator in ("site:python.org", "SITE:python.org/doc", "lang:EN", "loc:zzzz", 'site:"a.com"'):
        query = f"{'w' * 400} {operator}"
        assert provider._build_payload(SearchRequest(query=query))["query"] == query
    for operator in ("-site:a.com", "+site:a.com", '"site:a.com"', '"b site:a.com"', '"b site:a.com', "(site:a.com)"):
        with pytest.raises(ProviderError, match="at most 400 characters"):
            YouMcpProvider(transport=transport).search(SearchRequest(query=f"{'w' * 390} {operator}"))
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
    with pytest.raises(
        UnsupportedParameterError, match="reads only count, freshness, query in vendor_options"
    ) as caught:
        YouMcpProvider(transport=transport).search(SearchRequest(query="hi", provider_options=options))
    assert caught.value.values == {"provider_options": ["offset", "safesearch"]}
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
