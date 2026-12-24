"""What a hit gives its caller on both routers: enough results, its own URL and data APIs, or its backend's refusal."""

from __future__ import annotations

from dataclasses import replace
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
    WebRouter,
)
from web_router.cache.key import cache_key
from web_router.cache.served import permitted, request_params, served_page
from web_router.providers.exa import ExaProvider
from web_router.registry import register_provider, unregister_provider
from web_router.types import SearchRequest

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
    ("first", "asked"),
    [
        (A + "#access_token=SECRET", A),
        ("HTTPS://Example.com:443/a", A),
        ("HTTPS://Example.com/a#/pricing", A + "#/pricing"),
    ],
    ids=["fragment", "spelling", "hash route"],
)
async def test_a_hit_page_carries_nothing_of_the_first_call(
    fake_extract_provider: Any, build: Build, first: str, asked: str
) -> None:
    router = build("fake")
    vendor = router.get_extract_provider("fake")
    extra = {"metadata": {"sourceURL": first, "scrapeId": "job-7"}, "set-cookie": "session=1"}
    page = ExtractedDocument(url=first, content="words " * 20, format="markdown", extra=extra)
    vendor._respond = lambda request, urls: ExtractResponse(provider="fake", documents=[page])
    [live] = (await of(router.extract(first))).documents
    key = cache_key("extract", {"url": asked, "format": "markdown"})
    [entry] = await of(router._cache.cache_store.get_many([key]))
    [hit] = (await of(router.extract(asked))).documents

    assert live.extra == extra
    assert (hit.cache.status, hit.url, hit.extra, entry.payload.extra) == ("hit", asked, {}, {})
    assert "SECRET" not in entry.model_dump_json() + hit.model_dump_json()


async def test_a_hit_page_keeps_the_url_a_redirect_took_it_to(fake_extract_provider: Any, build: Build) -> None:
    router = build("fake")
    vendor = router.get_extract_provider("fake")
    moved = ExtractedDocument(url="https://example.com/moved#top", content="words " * 20, format="markdown")
    vendor._respond = lambda request, urls: ExtractResponse(provider="fake", documents=[moved])
    await of(router.extract(A))
    [hit] = (await of(router.extract(A))).documents

    assert (hit.cache.status, hit.url) == ("hit", "https://example.com/moved")


def test_a_page_another_service_stored_is_served_without_its_first_callers_fragment_or_extra(
    fake_extract_provider: Any,
) -> None:
    with WebRouter("fake", cache="memory") as router:
        router.extract(A)
        looked = router._cache.lookup("extract", {"url": A, "format": "markdown"})  # type: ignore[union-attr]
    theirs = looked.entry.payload.model_copy(
        update={"url": "https://example.com/moved#access_token=SECRET", "extra": {"set-cookie": "session=1"}}
    )

    page = served_page(replace(looked, entry=looked.entry.model_copy(update={"payload": theirs})))

    assert (page.url, page.extra) == ("https://example.com/moved", {})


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


def test_a_backend_is_asked_about_a_hit_in_the_mode_a_pinned_id_sets(monkeypatch: pytest.MonkeyPatch) -> None:
    modes: list[str | None] = []
    monkeypatch.setattr(ExaProvider, "validate", lambda self, request: modes.append(request.mode))
    with WebRouter(cache="memory", provider_config={"exa": {"api_key": "unused"}}) as router:
        chain, request = router.get_provider("exa:exa-instant"), SearchRequest(query=Q)
        looked = replace(router._cache.keyed("search", {"query": Q}), entry=object())  # type: ignore[union-attr]
        permitted(looked, "search", chain, request)

    assert modes == [request_params(chain, request)["mode"]] and modes[0]
