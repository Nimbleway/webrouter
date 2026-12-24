"""What ``Cache.store`` keeps of a response, and what it leaves out or refuses."""

from __future__ import annotations

from threading import Lock
from typing import Any

import pytest
from pydantic import BaseModel

from tests.cache._routers import of
from tests.cache._stores import cache_of, response
from web_router import AnswerResponse, ExtractedDocument, SearchResponse, SearchResult
from web_router.cache import AsyncMemoryCacheStore, Cache, MemoryCacheStore
from web_router.cache.caller import held
from web_router.types_cache_info import CacheInfo
from web_router.types_decision import DecisionRecord

Q = {"query": "nvidia q3 earnings"}


def test_an_entry_records_its_scope_and_its_writer() -> None:
    cache, _ = cache_of(scope="team-7", written_by="search-api")
    cache.store(cache.lookup("search", Q), response("brave"), "brave")

    entry = cache.lookup("search", Q).entry

    assert entry is not None and (entry.scope, entry.written_by) == ("team-7", "search-api")


def test_a_stored_response_keeps_no_data_api_matches() -> None:
    matched = response("brave").model_copy(update={"data_apis": ["a match"]})

    assert held(matched).data_apis == []


def test_a_registered_tools_own_model_keeps_every_field() -> None:
    class Listing(BaseModel):
        raw: str
        cost_usd: float
        request_id: str

    listing = Listing(raw="<html>", cost_usd=12.5, request_id="order-7")

    assert held(listing) == listing and held(listing) is not listing


def test_a_stored_response_keeps_no_callers_identity() -> None:
    cache, _ = cache_of()
    theirs = {
        "request_id": "theirs",
        "raw": {"theirs": True},
        "decision": DecisionRecord.model_construct(),
        "elapsed_s": 1.5,
        "cost_usd": 0.01,
        "cost_source": "stated",
        "cache": CacheInfo(status="miss"),
    }
    first = response("brave").model_copy(update=theirs)
    cache.store(cache.lookup("search", Q), first, "brave")

    stored = cache.lookup("search", Q).entry

    assert stored is not None and [getattr(stored.payload, name) for name in theirs] == [None] * len(theirs)


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_a_store_that_could_not_be_read_is_not_written_to_in_that_call(asynchronous: bool) -> None:
    store: Any = AsyncMemoryCacheStore() if asynchronous else MemoryCacheStore()
    cache, asked = Cache(store), []

    def down(*args: Any) -> Any:
        asked.append(args)
        raise TimeoutError

    async def adown(*args: Any) -> Any:
        return down(*args)

    store.get_many = store.set = adown if asynchronous else down
    looked = await of(cache.alookup("search", Q) if asynchronous else cache.lookup("search", Q))
    info = await of((cache.astore if asynchronous else cache.store)(looked, response("brave"), "brave"))

    assert (info.status, info.reason, len(asked)) == ("miss", "store_error", 1)


@pytest.mark.parametrize("asynchronous", [False, True], ids=["sync", "async"])
async def test_a_response_that_cannot_be_copied_is_not_stored_and_never_fails_the_call(asynchronous: bool) -> None:
    found = SearchResult(url="https://example.com/", extra={"lock": Lock()})
    locked = SearchResponse(provider="brave", query=Q["query"], results=[found])
    if asynchronous:
        cache = Cache(AsyncMemoryCacheStore())
        info = await cache.astore(await cache.alookup("search", Q), locked, "brave")
    else:
        cache = Cache(MemoryCacheStore())
        info = cache.store(cache.lookup("search", Q), locked, "brave")

    assert (info.status, info.reason) == ("miss", "store_error")


def test_an_answer_the_vendor_stopped_early_or_an_error_page_is_never_stored() -> None:
    cache, _ = cache_of()
    partial = AnswerResponse(provider="you", query="q", answer="half", outcome="partial")
    blocked = ExtractedDocument(url="https://example.com/", content="Access denied", format="markdown", status_code=403)
    page = {"url": "https://example.com/", "format": "markdown"}

    cache.store(cache.lookup("answer", Q), partial, "you")
    cache.store(cache.lookup("extract", page), blocked, "jina")

    assert cache.lookup("answer", Q).info.status == "miss"
    assert cache.lookup("extract", page).info.status == "miss"


def test_an_entry_over_the_stores_limit_reports_too_large() -> None:
    cache = Cache(MemoryCacheStore(max_entry_bytes=100))

    info = cache.store(cache.lookup("search", Q), response("brave", results=50), "brave")

    assert (info.status, info.reason) == ("bypass", "too_large")
