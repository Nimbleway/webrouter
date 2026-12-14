"""What Tavily's API receives over httpx: the URL, key, headers, body and timeout of each call, sync and async."""

from __future__ import annotations

import json

import httpx
import pytest

from web_router.constants_tavily import TAVILY_SDK_ONLY_OPTIONS
from web_router.constants_user_agent import WEB_ROUTER_USER_AGENT
from web_router.exceptions import ConfigurationError
from web_router.providers._deadline import call_deadline
from web_router.providers.tavily import TavilyExtractProvider, TavilyProvider
from web_router.types import ExtractRequest, SearchRequest

URL = "https://example.com"


SDK_ONLY_OPTIONS = (
    "session",
    "client",
    "proxies",
    "client_source",
    "project_id",
    "org_id",
    "session_id",
    "human_id",
    "client_name",
)


def test_all_sdk_only_options_have_a_refusal_case() -> None:
    assert set(SDK_ONLY_OPTIONS) == TAVILY_SDK_ONLY_OPTIONS


@pytest.mark.parametrize("option", SDK_ONLY_OPTIONS)
def test_an_option_only_the_sdk_took_is_refused_by_name(option: str) -> None:
    """A requests.Session, an SDK's own async client or a tracking id would otherwise fail inside httpx."""
    for cls in (TavilyProvider, TavilyExtractProvider):
        with pytest.raises(ConfigurationError, match=f"{option}=.*headers="):
            cls(api_key="test-key", **{option: object()})


def _recording(seen: list[httpx.Request]) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"query": "q", "results": [{"url": "https://a.com", "content": "c"}]})

    return httpx.MockTransport(handle)


async def test_both_paths_send_the_key_and_webrouter_as_the_user_agent() -> None:
    seen: list[httpx.Request] = []
    provider = TavilyProvider(api_key="test-key", transport=_recording(seen))

    provider.search(SearchRequest(query="q"))
    await provider.asearch(SearchRequest(query="q"))

    for request in seen:
        assert request.url == "https://api.tavily.com/search"
        assert request.headers["user-agent"] == WEB_ROUTER_USER_AGENT
        assert request.headers["authorization"] == "Bearer test-key"
        assert "x-tavily-access-mode" not in request.headers


def test_a_callers_headers_win_over_the_environments_and_the_keyless_one_in_any_case(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TAVILY_PROJECT", "from-env")
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    seen: list[httpx.Request] = []
    headers = {"x-project-id": "mine", "x-tavily-access-mode": "custom"}
    TavilyProvider(allow_keyless=True, transport=_recording(seen), headers=headers).search(SearchRequest(query="q"))
    assert seen[0].headers.get_list("x-project-id") == ["mine"]
    assert seen[0].headers.get_list("x-tavily-access-mode") == ["custom"]


def test_a_keyed_callers_authorization_and_accept_replace_ours_in_any_case() -> None:
    seen: list[httpx.Request] = []
    headers = {"authorization": "Bearer theirs", "accept": "text/plain"}
    TavilyProvider(api_key="test-key", transport=_recording(seen), headers=headers).search(SearchRequest(query="q"))
    assert seen[0].headers.get_list("authorization") == ["Bearer theirs"]
    assert seen[0].headers.get_list("accept") == ["text/plain"]


def test_a_keyless_call_says_so_and_sends_no_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    seen: list[httpx.Request] = []
    response = TavilyProvider(allow_keyless=True, transport=_recording(seen)).search(SearchRequest(query="q"))
    assert seen[0].headers["x-tavily-access-mode"] == "keyless"
    assert "authorization" not in seen[0].headers
    assert response.cost_usd == 0.0


def test_a_project_and_organization_set_in_the_environment_are_sent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TAVILY_PROJECT", "proj-1")
    monkeypatch.setenv("TAVILY_ORG_ID", "org-1")
    seen: list[httpx.Request] = []
    TavilyProvider(api_key="test-key", transport=_recording(seen)).search(SearchRequest(query="q"))
    assert (seen[0].headers["x-project-id"], seen[0].headers["x-tavily-orgid"]) == ("proj-1", "org-1")


def test_the_timeout_is_the_http_timeout_capped_and_kept_out_of_the_body() -> None:
    seen: list[httpx.Request] = []
    provider = TavilyProvider(api_key="test-key", transport=_recording(seen))
    provider.search(SearchRequest(query="q"))
    provider.search(SearchRequest(query="q", provider_options={"timeout": 500, "session_id": "s-1"}))
    assert [request.extensions["timeout"]["read"] for request in seen] == [60.0, 120.0]
    assert all("timeout" not in request.content.decode() for request in seen)
    assert seen[1].headers["x-session-id"] == "s-1" and "session_id" not in seen[1].content.decode()


async def test_an_extract_sends_its_timeout_in_the_body_and_reads_an_answer_with_no_failures() -> None:
    """Tavily bounds its own fetching by the body's timeout, so the 30s default is sent, as the HTTP one too."""
    seen: list[httpx.Request] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"results": [{"url": URL, "raw_content": "# Example"}]})

    extractor = TavilyExtractProvider(api_key="test-key", transport=httpx.MockTransport(handle))
    response = await extractor.aextract(ExtractRequest(urls=[URL]))

    assert seen[0].url == "https://api.tavily.com/extract"
    assert json.loads(seen[0].content) == {"urls": [URL], "format": "markdown", "timeout": 30.0}
    assert seen[0].extensions["timeout"]["read"] == 30.0
    assert response.documents[0].content == "# Example" and response.raw[0]["failed_results"] == []


async def test_a_long_deadline_leaves_each_calls_own_timeout() -> None:
    """The deadline clamps the timeout each payload carries; it never swaps in the client's 60s for extract's 30s."""
    seen: list[httpx.Request] = []
    with call_deadline(100):
        TavilyProvider(api_key="test-key", transport=_recording(seen)).search(SearchRequest(query="q"))
        await TavilyExtractProvider(api_key="test-key", transport=_recording(seen)).aextract(ExtractRequest(urls=[URL]))
    assert [request.extensions["timeout"]["read"] for request in seen] == [60.0, 30.0]
