"""A router built with ``cache=``: what a hit, a miss and a bypass return, and the invariants the design holds."""

from __future__ import annotations

from typing import Any

import pytest

from tests.cache._stores import Clock
from web_router import AsyncWebRouter, Budget, WebRouter
from web_router.cache import AsyncMemoryCacheStore, MemoryCacheStore
from web_router.cache.cache import Cache

Q = "nvidia q3 earnings"


@pytest.fixture
def router(fake_provider: Any) -> Any:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        yield router


def _vendor(router: WebRouter) -> Any:
    return router.get_provider("fake")


def test_a_repeat_search_is_served_from_the_cache_at_no_cost(router: WebRouter) -> None:
    live = router.search(Q, max_results=1)
    hit = router.search("  NVIDIA Q3 earnings ", max_results=1)

    assert len(_vendor(router).requests) == 1
    assert live.cache is not None and live.cache.status == "miss"
    assert hit.cache is not None and hit.cache.status == "hit" and hit.cache.match == "exact"
    assert hit.cache.vendor == "fake"
    assert (hit.cost_usd, hit.cost_source) == (0.0, "cached")
    assert hit.results == live.results


def test_a_hit_carries_the_callers_query_and_no_other_callers_identity(router: WebRouter) -> None:
    router.search(Q)
    hit = router.search(Q.upper())

    assert hit.query == Q.upper()
    assert (hit.request_id, hit.raw, hit.decision) == (None, None, None)


@pytest.mark.parametrize(
    "changed",
    [
        {"include_domains": ["sec.gov"]},
        {"exclude_domains": ["reddit.com"]},
        {"recency": "week"},
        {"safe_search": "strict"},
        {"country": "US"},
        {"locale": "en"},
        {"search_depth": "deep"},
    ],
)
def test_each_changed_filter_is_a_miss(router: WebRouter, changed: dict[str, Any]) -> None:
    router.search(Q)
    response = router.search(Q, **changed)

    assert response.cache is not None and response.cache.status == "miss"
    assert len(_vendor(router).requests) == 2


def test_a_changed_index_is_a_miss() -> None:
    from web_router.cache.key import cache_key

    assert cache_key("search", {"query": Q, "index": "news"}) != cache_key("search", {"query": Q})


def test_max_age_zero_goes_live_and_still_stores(fake_provider: Any) -> None:
    clock = Clock()
    with WebRouter("fake", cache=Cache(MemoryCacheStore(clock=clock), clock=clock)) as router:
        router.search(Q)
        clock.now += 100
        fresh = router.search(Q, max_age=0)
        clock.now += 1
        hit = router.search(Q, max_age=50)

    assert fresh.cache is not None and (fresh.cache.status, fresh.cache.reason) == ("miss", "max_age_0")
    assert hit.cache is not None and hit.cache.status == "hit" and hit.cache.age_s == pytest.approx(1.0)
    assert len(router.get_provider("fake").requests) == 2


def test_nothing_older_than_the_calls_max_age_or_the_default_is_served(fake_provider: Any) -> None:
    clock = Clock()
    with WebRouter("fake", cache=Cache(MemoryCacheStore(clock=clock), clock=clock, max_age=600)) as router:
        router.search(Q)
        clock.now += 61
        assert router.search(Q, max_age=60).cache.status == "miss"  # type: ignore[union-attr]
        clock.now += 599
        assert router.search(Q, max_age=3_600).cache.status == "hit"  # type: ignore[union-attr]
        clock.now += 601
        assert router.search(Q, max_age=3_600).cache.status == "miss"  # type: ignore[union-attr]


def test_vendor_options_bypass_the_cache_and_are_never_stored(router: WebRouter) -> None:
    first = router.search(Q, provider_options={"x": 1})
    second = router.search(Q, provider_options={"x": 1})

    assert first.cache is not None and (first.cache.status, first.cache.reason) == ("bypass", "provider_options")
    assert second.cache is not None and second.cache.status == "bypass"
    assert len(_vendor(router).requests) == 2


def test_a_hit_reserves_no_budget(router: WebRouter) -> None:
    router.search(Q)

    hit = router.search(Q, budget=Budget(max_cost_usd=0.0))

    assert hit.cache is not None and hit.cache.status == "hit"


def test_a_cache_error_never_fails_a_call(fake_provider: Any) -> None:
    class Broken:
        def get_many(self, keys: list[str]) -> list[Any]:
            raise OSError("disk gone")

        def set(self, key: str, entry: Any, ttl_s: float) -> None:
            raise OSError("disk gone")

        def delete(self, keys: list[str]) -> None:
            raise OSError("disk gone")

    with WebRouter("fake", cache=Broken()) as router:
        response = router.search(Q)

    assert response.results
    assert response.cache is not None and (response.cache.status, response.cache.reason) == ("miss", "store_error")


def test_a_failed_call_stores_nothing(fake_provider: Any) -> None:
    store = MemoryCacheStore()
    with WebRouter("fake", cache=store) as router:
        vendor = router.get_provider("fake")
        vendor._respond = lambda request: (_ for _ in ()).throw(RuntimeError("down"))  # type: ignore[method-assign]
        with pytest.raises(Exception):  # noqa: B017 -- whichever error the router wraps it in
            router.search(Q)

    assert store.size_bytes == 0


def test_two_scopes_never_share_an_entry(fake_provider: Any) -> None:
    store = MemoryCacheStore()
    with (
        WebRouter("fake", cache=Cache(store, scope="team-7")) as team_7,
        WebRouter("fake", cache=Cache(store, scope="team-8")) as team_8,
    ):
        team_7.search(Q)
        other = team_8.search(Q)
        same = team_7.search(Q)

    assert other.cache is not None and other.cache.status == "miss"
    assert same.cache is not None and same.cache.status == "hit"


def test_a_multi_url_extract_sends_only_the_misses_and_marks_each_page(fake_extract_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        router.extract("https://example.com/a")
        response = router.extract(["https://example.com/a", "https://example.com/b"])
        again = router.extract(["https://example.com/b", "https://example.com/a"])
        calls = router.get_extract_provider("fake").calls

    assert calls == [["https://example.com/a"], ["https://example.com/b"]]
    assert [page.cache.status for page in response.documents] == ["hit", "miss"]  # type: ignore[union-attr]
    assert response.urls == ["https://example.com/a", "https://example.com/b"]
    assert again.provider == "cache" and (again.cost_usd, again.cost_source) == (0.0, "cached")
    assert again.urls == ["https://example.com/b", "https://example.com/a"]
    assert {page.cache.vendor for page in again.documents} == {"fake"}  # type: ignore[union-attr]


def test_an_extract_format_is_part_of_the_key(fake_extract_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        router.extract("https://example.com/a")
        html = router.extract("https://example.com/a", format="html")
        markdown = router.extract("https://example.com/a", format="markdown")

    assert html.documents[0].cache.status == "miss"  # type: ignore[union-attr]
    assert markdown.documents[0].cache.status == "hit"  # type: ignore[union-attr]


def test_a_repeat_answer_is_served_from_the_cache(fake_answer_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        router.answer(Q)
        hit = router.answer(Q)

    assert hit.cache is not None and hit.cache.status == "hit"
    assert hit.answer == "the answer" and hit.cost_source == "cached"


def test_a_partial_answer_is_never_stored(fake_answer_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        vendor = router.get_answer_provider("fake")
        answer = vendor._answer
        vendor._answer = lambda request: answer(request).model_copy(update={"outcome": "partial"})  # type: ignore[method-assign]
        router.answer(Q)
        again = router.answer(Q)

    assert again.cache is not None and again.cache.status == "miss"


async def test_the_async_router_serves_hits_too(fake_provider: Any, fake_extract_provider: Any) -> None:
    async with AsyncWebRouter("fake", cache=AsyncMemoryCacheStore()) as router:
        await router.search(Q)
        hit = await router.search(Q)
        await router.extract(["https://example.com/a"])
        pages = await router.extract(["https://example.com/a", "https://example.com/b"])

    assert hit.cache is not None and hit.cache.status == "hit"
    assert [page.cache.status for page in pages.documents] == ["hit", "miss"]  # type: ignore[union-attr]


def test_a_router_without_a_cache_reports_none(fake_provider: Any) -> None:
    with WebRouter("fake", cache=None) as router:
        assert router.search(Q).cache is None


def test_an_expired_entry_is_never_served_when_the_live_call_fails(fake_provider: Any) -> None:
    clock = Clock()
    with WebRouter("fake", cache=Cache(MemoryCacheStore(clock=clock), clock=clock, max_age=60)) as router:
        router.search(Q)
        clock.now += 61
        vendor = router.get_provider("fake")
        vendor._respond = lambda request: (_ for _ in ()).throw(RuntimeError("down"))  # type: ignore[method-assign]

        with pytest.raises(Exception, match="down"):
            router.search(Q)


@pytest.mark.parametrize("max_results", [None, 1])
def test_a_hit_is_a_copy_a_caller_may_change(fake_provider: Any, max_results: int | None) -> None:
    class KeepsObjects:
        def __init__(self) -> None:
            self.items: dict[str, Any] = {}

        def get_many(self, keys: list[str]) -> list[Any]:
            return [self.items.get(key) for key in keys]

        def set(self, key: str, entry: Any, ttl_s: float) -> None:
            self.items[key] = entry

        def delete(self, keys: list[str]) -> None:
            pass

    with WebRouter("fake", cache=KeepsObjects()) as router:
        live = router.search(Q, max_results=max_results)
        hit = router.search(Q, max_results=max_results)
        hit.results[0].title = "changed"
        live.results[0].title = "changed"
        again = router.search(Q, max_results=max_results)

    assert again.cache.status == "hit" and again.results[0].title == "Example"  # type: ignore[union-attr]
