"""What a hit gives its caller on both routers: enough results, its own URL and data APIs, or its backend's refusal."""

from __future__ import annotations

from typing import Any

import pytest

from tests.cache._routers import A, B, Build, Q, of
from tests.conftest import FakeProvider
from web_router import (
    ExtractedDocument,
    ExtractResponse,
    SearchResponse,
    SearchResult,
    UnsupportedFormatError,
    UnsupportedParameterError,
)
from web_router.cache.key import cache_key
from web_router.registry import register_provider, unregister_provider

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests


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


async def test_a_capped_vendors_list_is_served_again_but_never_for_more_or_for_another_vendor(build: Build) -> None:
    def returning(name: str, cap: int) -> type[FakeProvider]:
        def respond(self: Any, request: Any) -> SearchResponse:
            found = [SearchResult(url=A)] * min(request.max_results, cap)
            return SearchResponse(provider=name, query=request.query, results=found)

        return type(name.title(), (FakeProvider,), {"name": name, "_respond": respond})

    register_provider("capped", returning("capped", 20))
    register_provider("uncapped", returning("uncapped", 100))
    try:
        router = build("capped")
        await of(router.search(Q, max_results=50))
        same = await of(router.search(Q, max_results=50))
        more = await of(router.search(Q, max_results=60))
        other = await of(router.search(Q, max_results=50, provider="uncapped"))
    finally:
        unregister_provider("capped")
        unregister_provider("uncapped")

    assert (same.cache.status, len(same.results)) == ("hit", 20)
    assert more.cache.status == "miss"
    assert (other.cache.status, len(other.results)) == ("miss", 50)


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
