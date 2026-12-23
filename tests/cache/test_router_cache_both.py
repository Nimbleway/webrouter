"""What a router's cache does on both routers alike: the vendor each entry names, failures kept, and what is logged."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from tests.cache._routers import AUTO, PDF, A, B, Build, C, Q, of
from tests.conftest import FakeProvider
from web_router import (
    AsyncWebRouter,
    ExtractedDocument,
    ExtractFailure,
    ExtractResponse,
    SearchResponse,
    SearchResult,
    UnsupportedFormatError,
    UnsupportedParameterError,
    WebRouter,
)
from web_router.cache import AsyncMemoryCacheStore
from web_router.cache.key import cache_key
from web_router.cache.served import request_params
from web_router.constants_extract import MSG_EXTRACT_RAW_PDF
from web_router.exceptions import DeadlineExceededError
from web_router.exceptions_budget import BudgetExceededError
from web_router.registry import (
    register_provider,
    unregister_provider,
)

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests


async def test_each_page_auto_merges_is_stored_under_the_vendor_that_read_it(members: None, build: Build) -> None:
    router = build("auto", router=AUTO, per_vendor=True)
    await of(router.extract([A, B, PDF]))
    again = await of(router.extract([A, B, PDF]))
    theirs = await of(router.extract(B, provider="second"))
    pinned = await of(router.extract(A, provider="second"))

    assert [page.cache.vendor for page in again.documents] == ["first", "second", "parser"]
    assert theirs.documents[0].cache.status == "hit"
    assert pinned.documents[0].cache.status == "miss" and pinned.documents[0].content.startswith("second")


async def test_a_page_auto_passed_over_never_names_the_vendor_of_the_one_it_kept(members: None, build: Build) -> None:
    router = build("auto", router=AUTO)
    first = router.get_extract_provider("auto")._member(0)
    junk = ExtractedDocument(url=A, content="%PDF-1.7", format="markdown", warnings=[MSG_EXTRACT_RAW_PDF])
    first._respond = lambda request, urls: ExtractResponse(provider="first", documents=[junk])
    live = await of(router.extract(A))
    hit = await of(router.extract(A))

    assert live.documents[0].content.startswith("second")
    assert (hit.documents[0].cache.status, hit.documents[0].cache.vendor) == ("hit", "second")


async def test_a_page_two_vendors_read_alike_names_the_one_auto_kept(members: None, build: Build) -> None:
    router = build("auto", router=AUTO)
    chain = router.get_extract_provider("auto")
    elsewhere = ExtractedDocument(url="https://elsewhere.test/", content="Another site. " * 9, format="markdown")
    for position, name in enumerate(("first", "second")):  # an off-site page is passed over while a member is left
        answer = ExtractResponse(provider=name, documents=[elsewhere])
        chain._member(position)._respond = lambda request, urls, answer=answer: answer
    await of(router.extract(A))
    hit = await of(router.extract(A))

    assert (hit.documents[0].cache.status, hit.documents[0].cache.vendor) == ("hit", "second")


async def test_a_pinned_call_is_served_only_its_vendors_response(build: Build) -> None:
    other = type("Other", (FakeProvider,), {"name": "other"})
    register_provider("fake", FakeProvider)
    register_provider("other", other)
    try:
        router = build("fake", per_vendor=True)
        await of(router.search(Q))
        theirs = await of(router.search(Q, provider="other"))
        mine = await of(router.search(Q))
    finally:
        unregister_provider("fake")
        unregister_provider("other")

    assert theirs.cache.status == "miss"
    assert (mine.cache.status, mine.cache.vendor) == ("hit", "fake")


async def test_every_hit_is_logged_at_zero_cost(
    fake_provider: Any, fake_extract_provider: Any, build: Build, tmp_path: Any
) -> None:
    router = build("fake")
    log = router.log_spend(tmp_path / "spend.jsonl")
    for _ in range(2):
        await of(router.search(Q))
        await of(router.extract(A))

    live, hits = log.entries()[:2], log.entries()[2:]
    assert all(entry.cost_source != "cached" for entry in live) and len(hits) == 2
    assert [(entry.cost_usd, entry.cost_source, entry.provider) for entry in hits] == [
        (0.0, "cached", "fake"),
        (0.0, "cached", "cache"),
    ]


@pytest.mark.parametrize(
    "error", [DeadlineExceededError("fake", 1.0), BudgetExceededError({"fake": "price"})], ids=["deadline", "budget"]
)
async def test_the_hits_are_kept_when_the_misses_run_out_of_time_or_money(
    fake_extract_provider: Any, build: Build, tmp_path: Path, error: Exception
) -> None:
    router = build("fake")
    await of(router.extract(A))
    log = router.log_spend(tmp_path / "spend.jsonl")

    def routed(*args: Any) -> Any:
        raise error

    router._routed = router._arouted = routed
    response = await of(router.extract([A, B]))

    assert response.urls == [A] and [failure.url for failure in response.failures] == [B]
    assert [entry.cost_source for entry in log.entries()] == ["cached"]


async def test_each_missed_url_keeps_its_own_failure(fake_extract_provider: Any, build: Build) -> None:
    router = build("fake")
    await of(router.extract(A))
    vendor = router.get_extract_provider("fake")
    why = {B: ("target", 404), C: ("rate_limit", 429)}
    vendor._respond = lambda request, urls: ExtractResponse(
        provider="fake",
        failures=[
            ExtractFailure(url=u, error=f"HTTP {why[u][1]}", kind=why[u][0], status_code=why[u][1]) for u in urls
        ],
    )
    response = await of(router.extract([A, B, C]))

    assert [(f.url, f.kind, f.status_code) for f in response.failures] == [(B, *why[B]), (C, *why[C])]


async def test_the_async_router_writes_an_extracts_pages_together(fake_extract_provider: Any) -> None:
    store, writing, most = AsyncMemoryCacheStore(), 0, 0
    keep = store.set

    async def slow(key: str, entry: Any, ttl_s: float) -> None:
        nonlocal writing, most
        writing += 1
        most = max(most, writing)
        await asyncio.sleep(0)
        writing -= 1
        await keep(key, entry, ttl_s)

    store.set = slow  # type: ignore[method-assign]
    async with AsyncWebRouter("fake", cache=store) as router:
        await router.extract([A, B, C])
        again = await router.extract([A, B, C])

    assert most == 3 and [page.cache.status for page in again.documents] == ["hit"] * 3  # type: ignore[union-attr]


def test_a_pinned_mode_is_part_of_what_a_call_is_keyed_by() -> None:
    from web_router.types import SearchRequest

    with WebRouter(cache=None, provider_config={"exa": {"api_key": "unused"}}) as router:
        request = SearchRequest(query=Q)
        pinned = request_params(router.get_provider("exa:exa-instant"), request)
        plain = request_params(router.get_provider("exa"), request)

    assert pinned["mode"] is not None and plain["mode"] is None


@pytest.mark.parametrize("cache", [None, "memory"])
async def test_the_event_loop_warning_names_the_callers_line(
    fake_provider: Any, fake_extract_provider: Any, cache: Any
) -> None:
    with (
        WebRouter("fake", cache=cache) as router,
        pytest.warns(RuntimeWarning, match="event loop") as warned,
    ):
        router.search(Q)
        router.extract(A)

    assert [warning.filename for warning in warned] == [__file__, __file__]


@pytest.mark.parametrize("stored_with", [True, False])
async def test_a_hit_names_the_data_apis_this_call_asked_for(
    fake_provider: Any, fake_extract_provider: Any, build: Build, stored_with: bool
) -> None:
    query, page = "datadog metrics api", "https://github.com/psf/requests"
    live, router = build("fake"), build("fake")
    await of(router.search(query, data_apis=stored_with))
    await of(router.extract(page, data_apis=stored_with))

    for asked in ({"data_apis": True}, {"data_apis": False}, {"configured_only": True}):
        hit, wanted = await of(router.search(query, **asked)), await of(live.search(query, max_age=0, **asked))
        found, expected = await of(router.extract(page, **asked)), await of(live.extract(page, max_age=0, **asked))

        assert hit.cache.status == found.documents[0].cache.status == "hit"
        assert hit.data_apis == wanted.data_apis
        assert found.documents[0].data_apis == expected.documents[0].data_apis
        if asked == {"data_apis": True}:
            assert hit.data_apis and found.documents[0].data_apis


async def test_the_async_router_keeps_the_last_page_of_a_repeated_url(fake_extract_provider: Any) -> None:
    store = AsyncMemoryCacheStore()
    keep, delays = store.set, iter([0.02, 0.0])

    async def slower_first(key: str, entry: Any, ttl_s: float) -> None:
        await asyncio.sleep(next(delays))
        await keep(key, entry, ttl_s)

    store.set = slower_first  # type: ignore[method-assign]
    async with AsyncWebRouter("fake", cache=store) as router:
        vendor: Any = router.get_extract_provider("fake")
        pages = [ExtractedDocument(url=A, content=text * 20, format="markdown") for text in ("older ", "newer ")]
        vendor._respond = lambda request, urls: ExtractResponse(provider="fake", documents=pages)
        await router.extract([A, A])
        hit = await router.extract(A)

    assert hit.documents[0].content.startswith("newer")


async def test_a_hit_is_cut_to_the_count_asked(fake_provider: Any, build: Build) -> None:
    router = build("fake")
    vendor = router.get_provider("fake")
    respond = vendor._respond
    vendor._respond = lambda request: respond(request).model_copy(update={"results": respond(request).results * 5})
    await of(router.search(Q, max_results=5))
    fewer = await of(router.search(Q, max_results=2))
    more = await of(router.search(Q, max_results=9))

    assert fewer.cache.status == "hit" and len(fewer.results) == 2
    assert more.cache.status == "miss"


async def test_a_list_a_vendor_capped_never_serves_a_longer_one(fake_provider: Any, build: Build) -> None:
    router = build("fake")
    vendor = router.get_provider("fake")
    vendor._respond = lambda request: SearchResponse(
        provider="fake", query=request.query, results=[SearchResult(url=A)] * min(request.max_results, 20)
    )
    await of(router.search(Q, max_results=50))
    again = await of(router.search(Q, max_results=50))
    held = await of(router.search(Q, max_results=20))

    assert (again.cache.status, held.cache.status, len(held.results)) == ("miss", "hit", 20)


@pytest.mark.parametrize(
    "first", [A + "#access_token=SECRET", A.replace("https://example.com", "HTTPS://Example.com:443")]
)
async def test_a_hit_page_carries_nothing_of_the_first_callers_url(
    fake_extract_provider: Any, build: Build, first: str
) -> None:
    router = build("fake")
    vendor = router.get_extract_provider("fake")
    respond = vendor._respond

    def echoing(request: Any, urls: list[str]) -> Any:
        [page] = respond(request, urls).documents
        extra = {"metadata": {"sourceURL": urls[0]}} if "#" in urls[0] else {"lang": "en"}
        return ExtractResponse(provider="fake", documents=[page.model_copy(update={"extra": extra})])

    vendor._respond = echoing
    await of(router.extract(first))
    entry = (await of(router._cache.cache_store.get_many([cache_key("extract", {"url": A, "format": "markdown"})])))[0]
    [hit] = (await of(router.extract(A))).documents

    assert (hit.cache.status, hit.url) == ("hit", A)
    assert "SECRET" not in entry.model_dump_json() + hit.model_dump_json()
    assert hit.extra == ({} if "#" in first else {"lang": "en"})


async def test_a_hit_page_keeps_the_url_a_redirect_took_it_to(fake_extract_provider: Any, build: Build) -> None:
    router = build("fake")
    vendor = router.get_extract_provider("fake")
    moved = ExtractedDocument(url="https://example.com/moved#top", content="words " * 20, format="markdown")
    vendor._respond = lambda request, urls: ExtractResponse(provider="fake", documents=[moved])
    await of(router.extract(A))
    [hit] = (await of(router.extract(A))).documents

    assert (hit.cache.status, hit.url) == ("hit", "https://example.com/moved")


async def test_a_backend_that_refuses_the_request_refuses_its_hit(
    fake_provider: Any, fake_extract_provider: Any, build: Build
) -> None:
    router = build("fake")
    await of(router.search(Q, recency="week"))
    await of(router.extract([A, B], format="html"))
    router.get_provider("fake").supported_parameters = frozenset()
    router.get_extract_provider("fake").supported_formats = frozenset({"markdown"})

    with pytest.raises(UnsupportedParameterError, match="recency"):
        await of(router.search(Q, recency="week"))
    with pytest.raises(UnsupportedFormatError):
        await of(router.extract([A, B], format="html"))
