"""A cached extract's harder cases: failures, repeats, formats, profiles and pages too large to keep."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from tests.cache._routers import A, B
from web_router import AsyncWebRouter, ProviderError, WebRouter
from web_router.cache import AsyncMemoryCacheStore, MemoryCacheStore


def _failing_after_first(vendor: Any) -> None:
    respond = vendor._respond

    def respond_once(request: Any, urls: list[str]) -> Any:
        if vendor.calls:
            raise ProviderError("fake", "down")
        return respond(request, urls)

    vendor._respond = respond_once


def test_an_extract_with_no_hit_still_raises_when_nothing_came_back(fake_extract_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        vendor = router.get_extract_provider("fake")
        vendor.calls.append(["earlier"])
        _failing_after_first(vendor)
        with pytest.raises(ProviderError):
            router.extract([A, B])


@pytest.mark.parametrize("cache", [None, "memory"])
def test_a_repeated_url_comes_back_as_often_as_asked(fake_extract_provider: Any, cache: Any) -> None:
    with WebRouter("fake", cache=cache) as router:
        first = router.extract([A, A])
        second = router.extract([A, A])

    assert first.urls == [A, A] and second.urls == [A, A]


def test_a_page_in_another_format_is_stored_under_the_format_it_holds(fake_extract_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        vendor = router.get_extract_provider("fake")
        respond = vendor._respond
        vendor._respond = lambda request, urls: respond(request, urls).model_copy(
            update={
                "documents": [page.model_copy(update={"format": "text"}) for page in respond(request, urls).documents]
            }
        )
        router.extract(A)  # asked for markdown, given text
        as_text = router.extract(A, format="text")
        as_markdown = router.extract(A)
        fresh = router.extract(A, max_age=0)

    assert as_text.documents[0].cache.status == "hit"  # type: ignore[union-attr]
    assert as_markdown.documents[0].cache.status == "miss"  # type: ignore[union-attr]
    assert fresh.documents[0].cache.reason == "max_age_0"  # type: ignore[union-attr]


def test_an_extract_with_a_saved_profile_reports_a_bypass(fake_extract_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        first = router.extract(A, profile="work")
        again = router.extract(A, profile="work")

    page = again.documents[0]
    assert (page.cache.status, page.cache.reason) == ("bypass", "profile")  # type: ignore[union-attr]
    assert first.documents[0].cache.status == "bypass"  # type: ignore[union-attr]


def test_a_hit_page_keeps_no_data_api_matches_from_the_store(fake_extract_provider: Any) -> None:
    from web_router.cache.served import served_page

    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        router.extract(A)
        looked = router._cache.lookup_many(  # type: ignore[union-attr]
            "extract", [{"url": A, "format": "markdown", "mode": None}]
        )[0]
    entry = looked.entry.model_copy(update={"payload": looked.entry.payload.model_copy(update={"data_apis": ["x"]})})

    assert served_page(replace(looked, entry=entry)).data_apis == []


def test_a_page_too_large_to_store_says_so(fake_extract_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore(max_entry_bytes=50)) as router:
        [page] = router.extract(A).documents

    assert page.cache is not None and (page.cache.status, page.cache.reason) == ("bypass", "too_large")


@pytest.mark.parametrize(("fails", "writes"), [(True, 1), (False, 5)])
def test_a_store_that_fails_is_asked_once_for_an_extracts_pages(
    fake_extract_provider: Any, fails: bool, writes: int
) -> None:
    store, asked = MemoryCacheStore(), []
    keep = store.set

    def counted(key: str, entry: Any, ttl_s: float) -> None:
        asked.append(key)
        if fails:
            raise TimeoutError
        keep(key, entry, ttl_s)

    store.set = counted  # type: ignore[method-assign]
    urls = [f"https://example.com/{number}" for number in range(5)]
    with WebRouter("fake", cache=store) as router:
        pages = router.extract(urls).documents

    assert [page.url for page in pages] == urls and len(asked) == writes
    assert {page.cache.reason for page in pages} == {"store_error" if fails else None}  # type: ignore[union-attr]


@pytest.mark.parametrize(("fails", "writes"), [(True, 1), (False, 5)])
async def test_an_async_store_that_fails_is_asked_once_for_a_repeated_url(
    fake_extract_provider: Any, fails: bool, writes: int
) -> None:
    store, asked = AsyncMemoryCacheStore(), []
    keep = store.set

    async def counted(key: str, entry: Any, ttl_s: float) -> None:
        asked.append(key)
        if fails:
            raise TimeoutError
        await keep(key, entry, ttl_s)

    store.set = counted  # type: ignore[method-assign]
    async with AsyncWebRouter("fake", cache=store) as router:
        pages = (await router.extract([A] * 5)).documents

    assert (len(pages), len(asked)) == (5, writes)
    assert {page.cache.reason for page in pages} == {"store_error" if fails else None}  # type: ignore[union-attr]
