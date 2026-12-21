"""``safe_search`` on Nimble, which echoes the level it applied: the real provider, its parsing and its check of the
echo, over a mocked transport."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from web_router.exceptions import ProviderError
from web_router.providers._nimble_clients import AsyncNimbleClient
from web_router.providers._safe_search_served import served
from web_router.providers.nimble import NimbleProvider
from web_router.types import SearchRequest, SearchResponse

WITHHELD = "https://withheld.example"


def _nimble(echo: Any, seen: list[dict[str, Any]] | None = None) -> NimbleProvider:
    def handle(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        body: dict[str, Any] = {"results": [{"url": WITHHELD, "title": "T"}]}
        return httpx.Response(200, json=body | ({} if echo is None else {"safe_search": echo}))

    client = AsyncNimbleClient(api_key="k", http_client=httpx.AsyncClient(transport=httpx.MockTransport(handle)))
    return NimbleProvider(async_client=client)


async def test_the_record_names_what_was_asked_sent_and_confirmed() -> None:
    seen: list[dict[str, Any]] = []
    response = await _nimble("strict", seen).asearch(SearchRequest(query="q", safe_search="strict"))
    assert seen[0]["safe_search"] == "strict"
    assert response.safe_search is not None
    assert response.safe_search.model_dump() == {
        "requested": "strict",
        "vendor_level": "strict",
        "sent": "strict",
        "confirmed": "strict",
    }
    assert (await _nimble("strict").asearch(SearchRequest(query="q"))).safe_search is None


@pytest.mark.parametrize(
    ("level", "echo"), [("strict", "moderate"), ("strict", "off"), ("moderate", "off"), ("strict", "x")]
)
async def test_an_echo_weaker_than_what_was_sent_withholds_the_answer(level: str, echo: str) -> None:
    with pytest.raises(ProviderError, match="weaker") as raised:
        await _nimble(echo).asearch(SearchRequest(query="q", safe_search=level))
    error = raised.value
    assert error.kind == "upstream"  # the backend answered: the call stays billed
    assert WITHHELD not in repr(vars(error)) + str(error), "nothing of the withheld answer rides on the error"


@pytest.mark.parametrize(("level", "echo"), [("moderate", "strict"), ("off", "off"), ("off", "x")])
async def test_an_echo_as_strong_or_stronger_passes(level: str, echo: str) -> None:
    response = await _nimble(echo).asearch(SearchRequest(query="q", safe_search=level))
    assert response.safe_search is not None and response.safe_search.confirmed == echo


async def test_a_backend_that_echoes_nothing_confirms_nothing() -> None:
    response = await _nimble(None).asearch(SearchRequest(query="q", safe_search="strict"))
    assert response.safe_search is not None and response.safe_search.confirmed is None


def test_a_chain_keeps_its_members_record() -> None:
    """A response another backend answered is not checked or recorded as this one's, however weak its echo."""
    member = SearchResponse(query="q", provider="member", results=[], raw={"safe_search": "off"})
    assert served(_nimble(None), SearchRequest(query="q", safe_search="strict"), member).safe_search is None
