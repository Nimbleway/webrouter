"""The router's cache on extract and answer, and on the async router."""

from __future__ import annotations

from typing import Any

from web_router import AsyncWebRouter, WebRouter
from web_router.cache import AsyncMemoryCacheStore, MemoryCacheStore

Q = "nvidia q3 earnings"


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
