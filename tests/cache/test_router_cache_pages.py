"""A cached extract's harder cases, the stored entry's contents, and what a router closes."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from web_router import AsyncWebRouter, ExtractedDocument, InvalidParameterError, ProviderError, WebRouter
from web_router.cache import AsyncMemoryCacheStore, MemoryCacheStore
from web_router.cache.served import page_storable

A, B = "https://example.com/a", "https://example.com/b"
Q = "nvidia q3 earnings"


def _failing_after_first(vendor: Any) -> None:
    respond = vendor._respond

    def respond_once(request: Any, urls: list[str]) -> Any:
        if vendor.calls:
            raise ProviderError("fake", "down")
        return respond(request, urls)

    vendor._respond = respond_once


def test_a_mixed_extract_keeps_its_hits_when_the_misses_fail(fake_extract_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        vendor = router.get_extract_provider("fake")
        router.extract(A)
        _failing_after_first(vendor)
        response = router.extract([A, B])

    assert response.urls == [A]
    assert response.documents[0].cache.status == "hit"  # type: ignore[union-attr]
    assert [failure.url for failure in response.failures] == [B]


async def test_the_async_router_keeps_its_hits_when_the_misses_fail(fake_extract_provider: Any) -> None:
    async with AsyncWebRouter("fake", cache=AsyncMemoryCacheStore()) as router:
        vendor = router.get_extract_provider("fake")
        await router.extract(A)
        _failing_after_first(vendor)
        response = await router.extract([A, B])

    assert response.urls == [A] and [failure.url for failure in response.failures] == [B]


def test_an_extract_with_no_hit_still_raises_when_nothing_came_back(fake_extract_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        vendor = router.get_extract_provider("fake")
        vendor.calls.append(["earlier"])
        _failing_after_first(vendor)
        with pytest.raises(ProviderError):
            router.extract([A, B])


def test_a_page_the_vendor_names_in_its_own_spelling_is_still_stored(fake_extract_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        vendor = router.get_extract_provider("fake")
        respond = vendor._respond

        def spelled(request: Any, urls: list[str]) -> Any:
            response = respond(request, urls)
            return response.model_copy(
                update={"documents": [page.model_copy(update={"url": page.url + "/"}) for page in response.documents]}
            )

        vendor._respond = spelled
        router.extract("https://example.com")
        again = router.extract("https://example.com")

    assert again.documents[0].cache.status == "hit"  # type: ignore[union-attr]
    assert len(vendor.calls) == 1


@pytest.mark.parametrize("cache", [None, "memory"])
def test_a_repeated_url_comes_back_as_often_as_asked(fake_extract_provider: Any, cache: Any) -> None:
    with WebRouter("fake", cache=cache) as router:
        first = router.extract([A, A])
        second = router.extract([A, A])

    assert first.urls == [A, A] and second.urls == [A, A]


@pytest.mark.parametrize("cache", [None, "memory"])
@pytest.mark.parametrize("max_age", [-1, float("nan"), True, "1h"])
def test_a_bad_max_age_is_refused_with_or_without_a_cache(fake_provider: Any, cache: Any, max_age: Any) -> None:
    with WebRouter("fake", cache=cache) as router, pytest.raises(InvalidParameterError, match="max_age"):
        router.search(Q, max_age=max_age)


def test_a_stored_entry_holds_no_callers_identity_or_matches(fake_provider: Any) -> None:
    store = MemoryCacheStore()
    with WebRouter("fake", cache=store) as router:
        router.search(Q)
    [entry] = store.get_many(list(store._slots))

    payload = entry.payload
    assert (payload.request_id, payload.raw, payload.decision, payload.cache, payload.cost_source) == (None,) * 5
    assert payload.data_apis == []


def test_a_hit_is_cut_to_the_count_asked(fake_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        vendor = router.get_provider("fake")
        respond = vendor._respond
        vendor._respond = lambda request: respond(request).model_copy(update={"results": respond(request).results * 5})
        router.search(Q, max_results=5)
        hit = router.search(Q, max_results=2)

    assert hit.cache.status == "hit" and len(hit.results) == 2  # type: ignore[union-attr]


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


async def test_the_async_router_never_stores_a_partial_answer(fake_answer_provider: Any) -> None:
    async with AsyncWebRouter("fake", cache=AsyncMemoryCacheStore()) as router:
        vendor = router.get_answer_provider("fake")
        answer = vendor._answer
        vendor._answer = lambda request: answer(request).model_copy(update={"outcome": "partial"})
        await router.answer(Q)
        again = await router.answer(Q)

    assert again.cache.status == "miss"  # type: ignore[union-attr]


def test_an_all_hit_extract_is_logged_once_at_zero_cost(fake_extract_provider: Any, tmp_path: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        log = router.log_spend(tmp_path / "spend.jsonl")
        router.extract(A)
        router.extract(A)

    live, hit = log.entries()
    assert (hit.cost_usd, hit.cost_source) == (0.0, "cached") and live.cost_source != "cached"


def test_only_a_page_the_site_answered_without_an_error_is_kept() -> None:
    page = ExtractedDocument(url=A, content="x", format="markdown")

    assert page_storable(page)
    assert not page_storable(page.model_copy(update={"status_code": 404}))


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

    assert as_text.documents[0].cache.status == "hit"  # type: ignore[union-attr]
    assert as_markdown.documents[0].cache.status == "miss"  # type: ignore[union-attr]


def test_an_extract_with_a_saved_profile_reports_a_bypass(fake_extract_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        first = router.extract(A, profile="work")
        again = router.extract(A, profile="work")

    page = again.documents[0]
    assert (page.cache.status, page.cache.reason) == ("bypass", "profile")  # type: ignore[union-attr]
    assert first.documents[0].cache.status == "bypass"  # type: ignore[union-attr]


def _closes(monkeypatch: pytest.MonkeyPatch, kind: str) -> list[str]:
    import web_router.cache as cache

    closed: list[str] = []
    store = getattr(cache, kind)
    name = "aclose" if kind.startswith("Async") else "close"
    original = getattr(store, name)

    if name == "aclose":

        async def aclose(self: Any) -> None:
            closed.append(kind)
            await original(self)

        monkeypatch.setattr(store, name, aclose)
    else:

        def close(self: Any) -> None:
            closed.append(kind)
            original(self)

        monkeypatch.setattr(store, name, close)
    return closed


async def test_the_async_router_closes_a_store_it_built(monkeypatch: pytest.MonkeyPatch, tmp_path: Any) -> None:
    closed = _closes(monkeypatch, "AsyncSqliteCacheStore")

    async with AsyncWebRouter(cache=str(tmp_path / "c.db")):
        pass

    assert closed == ["AsyncSqliteCacheStore"]


@pytest.mark.parametrize(
    "kwargs",
    [{"router": "no-such-router"}, {"provider_config": {"exa": {"async_client": object()}}}],
)
def test_a_router_that_fails_to_build_closes_the_store_it_built(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, kwargs: dict[str, Any]
) -> None:
    closed = _closes(monkeypatch, "SqliteCacheStore")

    with pytest.raises(Exception):  # noqa: B017 -- each refusal raises its own error
        WebRouter(cache=str(tmp_path / "c.db"), **kwargs)

    assert closed == ["SqliteCacheStore"]


async def test_an_async_router_that_fails_to_build_raises_its_own_error(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any
) -> None:
    from web_router import ConfigurationError

    closed = _closes(monkeypatch, "SqliteCacheStore")  # the async store closes through the sync one it wraps
    with pytest.raises(ConfigurationError) as caught:
        AsyncWebRouter(cache=str(tmp_path / "c.db"), router="no-such-router")

    assert "no-such-router" in str(caught.value)
    assert closed == ["SqliteCacheStore"]


def _respelled(vendor: Any, spell: Any) -> None:
    respond = vendor._respond

    def spelled(request: Any, urls: list[str]) -> Any:
        response = respond(request, urls)
        pages = [page.model_copy(update={"url": spell(page.url)}) for page in response.documents]
        return response.model_copy(update={"documents": pages})

    vendor._respond = spelled


def test_pages_are_matched_as_the_key_spells_their_urls(fake_extract_provider: Any) -> None:
    urls = ["https://Example.com/a", "https://Example.com/b"]
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        vendor = router.get_extract_provider("fake")
        _respelled(vendor, lambda url: url.lower())
        router.extract(urls)
        again = router.extract(urls)

    assert [page.cache.status for page in again.documents] == ["hit", "hit"]  # type: ignore[union-attr]


def test_one_page_under_an_unrelated_url_is_matched_to_the_one_url_asked(fake_extract_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        vendor = router.get_extract_provider("fake")
        _respelled(vendor, lambda url: "https://moved.example.org/")
        router.extract(A)
        again = router.extract(A)

    assert again.documents[0].cache.status == "hit"  # type: ignore[union-attr]


def test_pages_under_unrelated_urls_are_returned_unstored_and_say_why(fake_extract_provider: Any) -> None:
    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        vendor = router.get_extract_provider("fake")
        _respelled(vendor, lambda url: url.replace("example.com", "moved.example.org"))
        response = router.extract([A, B])

    assert [(page.cache.status, page.cache.reason) for page in response.documents] == [  # type: ignore[union-attr]
        ("miss", "unmatched"),
        ("miss", "unmatched"),
    ]


def test_a_hit_page_keeps_no_data_api_matches_from_the_store(fake_extract_provider: Any) -> None:
    from web_router.cache.served import served_page

    with WebRouter("fake", cache=MemoryCacheStore()) as router:
        router.extract(A)
        looked = router._cache.lookup_many(  # type: ignore[union-attr]
            "extract", [{"url": A, "format": "markdown", "mode": None}]
        )[0]
    entry = looked.entry.model_copy(update={"payload": looked.entry.payload.model_copy(update={"data_apis": ["x"]})})

    assert served_page(replace(looked, entry=entry)).data_apis == []
