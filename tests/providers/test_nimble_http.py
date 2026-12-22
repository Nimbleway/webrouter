"""The Nimble client sends what Nimble's own Python client sent, and retries and fails the same way."""

from __future__ import annotations

import json

import httpx
import pytest

from tests.providers._nimble_http_helpers import answers, record_sleeps, search, sync_client
from web_router.providers._nimble_base import OMIT
from web_router.providers._nimble_errors import (
    NimbleConnectionError,
    NimbleNotFoundError,
    NimbleStatusError,
    NimbleTimeoutError,
)
from web_router.providers._nimble_http import AsyncNimbleClient


@pytest.fixture(autouse=True)
def _no_waiting(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    return record_sleeps(monkeypatch)


def test_a_search_posts_its_fields_as_json_with_the_bearer_key_and_client_source() -> None:
    handler, seen = answers(httpx.Response(200, json={"results": []}))

    body = sync_client(handler, client_source="webrouter_oss").search(query="q", extra_body={"x": 1})

    assert body == {"results": []}
    assert str(seen[0].url) == "https://sdk.nimbleway.com/v2/search"
    assert json.loads(seen[0].content) == {"query": "q", "x": 1}
    assert seen[0].headers["authorization"] == "Bearer k"
    assert seen[0].headers["x-client-source"] == "webrouter_oss"


def test_a_get_sends_its_fields_as_the_query_and_quotes_ids_into_the_path() -> None:
    handler, seen = answers(httpx.Response(200, json={}), httpx.Response(200, json={}))
    client = sync_client(handler)

    client.extract.templates.list(limit=5, offset=10)
    client.agents.runs.result("r/1", agent_id="a b")

    assert seen[0].url.params == httpx.QueryParams({"limit": "5", "offset": "10"})
    assert seen[0].content == b"", "a GET carries no body"
    assert seen[1].url.raw_path == b"/v2/agents/a%20b/runs/r%2F1/result"
    with pytest.raises(ValueError, match="run_id"):
        client.agents.runs.get("", agent_id="a")


def test_headers_override_by_name_in_any_case_and_omit_drops_one() -> None:
    handler, seen = answers(httpx.Response(200, json={}))
    client = sync_client(handler, client_source="webrouter_oss", default_headers={"authorization": "Bearer mine"})

    client.search(query="q", extra_headers={"X-CLIENT-SOURCE": OMIT})

    assert seen[0].headers.get_list("authorization") == ["Bearer mine"]
    assert "x-client-source" not in seen[0].headers


async def test_omit_removes_a_pools_header_without_changing_the_pool() -> None:
    handler, seen = answers(httpx.Response(200, json={}), httpx.Response(200, json={}))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(handler), headers={"Authorization": "Bearer caller"}
    ) as pool:
        client = AsyncNimbleClient(http_client=pool, default_headers={"authorization": OMIT})
        await client.search(query="q")
        await client.search(query="q", extra_headers={"AUTHORIZATION": "Bearer override"})
        assert pool.headers["authorization"] == "Bearer caller"

    assert "authorization" not in seen[0].headers
    assert seen[1].headers.get_list("authorization") == ["Bearer override"]


def test_extra_query_a_per_call_timeout_and_a_base_url_s_own_path_are_kept() -> None:
    handler, seen = answers(httpx.Response(200, json={}))
    client = sync_client(handler, base_url="https://proxy.example/nimble/")

    client.search(query="q", extra_query={"debug": "1"}, timeout=3)

    assert str(seen[0].url) == "https://proxy.example/nimble/v2/search?debug=1"
    assert seen[0].extensions["timeout"] == httpx.Timeout(3).as_dict()


@pytest.mark.parametrize(
    ("answer", "kind", "message"),
    [
        (httpx.Response(404, text=" no such template "), NimbleNotFoundError, r"^no such template$"),
        (httpx.Response(400, json={"e": 1}), NimbleStatusError, r"^Error code: 400 - \{'e': 1\}$"),
        (httpx.Response(401), NimbleStatusError, r"^Error code: 401$"),
        (
            httpx.Response(302, headers={"location": "https://elsewhere.example"}),
            NimbleStatusError,
            r"^Error code: 302$",
        ),
    ],
)
def test_a_refusal_s_error_says_its_status_and_body_as_nimble_s_client_did(
    answer: httpx.Response, kind: type[NimbleStatusError], message: str
) -> None:
    handler, _ = answers(answer)

    with pytest.raises(kind, match=message) as caught:
        sync_client(handler).extract.templates.get("t")

    assert (caught.value.status_code, caught.value.response.status_code) == (answer.status_code,) * 2


@pytest.mark.parametrize("client_kind", ["sync", "async"])
@pytest.mark.parametrize(
    ("failure", "kind", "message"),
    [
        (httpx.ConnectError("refused"), NimbleConnectionError, "Connection error."),
        (httpx.ReadTimeout("slow"), NimbleTimeoutError, "Request timed out."),
    ],
)
def test_no_answer_after_every_retry_raises_from_the_httpx_error(
    client_kind: str, failure: Exception, kind: type[NimbleConnectionError], message: str
) -> None:
    handler, seen = answers(failure, failure, failure)

    with pytest.raises(kind, match=message) as caught:
        search(client_kind, handler, max_retries=2)

    assert len(seen) == 3
    assert caught.value.__cause__ is failure


@pytest.mark.parametrize("client_kind", ["sync", "async"])
def test_a_non_transport_error_is_not_retried_or_wrapped(client_kind: str, _no_waiting: list[float]) -> None:
    error = RuntimeError("bad client state")
    handler, seen = answers(error, httpx.Response(200, json={}))

    with pytest.raises(RuntimeError) as caught:
        search(client_kind, handler, max_retries=2)

    assert caught.value is error
    assert len(seen) == 1
    assert not _no_waiting
