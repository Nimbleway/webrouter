"""Which URL a live page is stored under: a page that cannot be told to be one URL's is returned, never stored."""

from __future__ import annotations

from typing import Any

import pytest

from tests.cache._routers import A, B, Build, C, of
from web_router import ExtractedDocument, ExtractFailure, ExtractResponse, WebRouter
from web_router.cache import MemoryCacheStore

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests
HOME = "https://example.com/"
ROUTE, OTHER_ROUTE = HOME + "#/pricing", HOME + "#!/docs"


def _respelled(vendor: Any, spell: Any) -> None:
    respond = vendor._respond

    def spelled(request: Any, urls: list[str]) -> Any:
        response = respond(request, urls)
        pages = [page.model_copy(update={"url": spell(page.url)}) for page in response.documents]
        return response.model_copy(update={"documents": pages})

    vendor._respond = spelled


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


def _answers(router: Any, pages: list[tuple[str, str]], failed: tuple[str, ...] = ()) -> Any:
    """Make the vendor batch every URL and return ``pages``, each a URL and its text, and ``failed``."""
    vendor = router.get_extract_provider("fake")
    vendor.batches_urls = True
    vendor._respond = lambda request, urls: ExtractResponse(
        provider="fake",
        documents=[ExtractedDocument(url=url, content=f"{text} " * 20, format="markdown") for url, text in pages],
        failures=[ExtractFailure(url=url, error="HTTP 503", status_code=503) for url in failed],
    )
    return router


async def _held(router: Any, url: str) -> str | None:
    """The text the cache serves for ``url``, or None on a miss."""
    _answers(router, [(url, "live")])
    [page] = (await of(router.extract(url))).documents
    return page.content.split()[0] if page.cache.status == "hit" else None


@pytest.mark.parametrize(
    ("spare", "kept"),
    [(A, None), (A + "?amp=1", "first")],
    ids=["the same name twice", "a page nobody asked for"],
)
async def test_a_spare_page_is_never_stored_for_the_url_that_failed(
    fake_extract_provider: Any, build: Build, spare: str, kept: str | None
) -> None:
    router = _answers(build("fake"), [(A, "first"), (spare, "spare")], failed=(B,))
    await of(router.extract([A, B]))

    assert await _held(router, B) is None
    assert await _held(router, A) == kept  # of two pages with one name, either may be the one that failed


@pytest.mark.parametrize("pages", [[(A, "slashed"), (A, "bare")], [(A, "slashed")]], ids=["both", "one"])
async def test_pages_a_vendor_gives_one_name_are_stored_for_neither_url(
    fake_extract_provider: Any, build: Build, pages: list[tuple[str, str]]
) -> None:
    router = _answers(build("fake"), [*pages, (C, "other")])  # the vendor drops the slash
    response = await of(router.extract([A + "/", A, C]))

    assert [page.cache.reason for page in response.documents] == [None, *["unmatched"] * len(pages)]
    assert await _held(router, C) == "other"
    assert await _held(router, A) is None and await _held(router, A + "/") is None


async def test_urls_that_differ_by_a_slash_are_kept_apart_when_the_vendor_does(
    fake_extract_provider: Any, build: Build
) -> None:
    router = _answers(build("fake"), [(A, "bare"), (A + "/", "slashed")])
    response = await of(router.extract([A + "/", A]))

    assert response.urls == [A + "/", A]
    assert (await _held(router, A), await _held(router, A + "/")) == ("bare", "slashed")


async def test_hash_routes_are_kept_apart_when_the_vendor_names_them(fake_extract_provider: Any, build: Build) -> None:
    router = _answers(build("fake"), [(ROUTE, "one"), (OTHER_ROUTE, "two"), (HOME, "home")])
    await of(router.extract([ROUTE, OTHER_ROUTE, HOME]))

    assert [await _held(router, url) for url in (ROUTE, OTHER_ROUTE, HOME)] == ["one", "two", "home"]


async def test_a_named_hash_route_is_stored_though_another_failed(fake_extract_provider: Any, build: Build) -> None:
    router = _answers(build("fake"), [(OTHER_ROUTE, "two")], failed=(ROUTE,))
    await of(router.extract([ROUTE, OTHER_ROUTE]))

    assert (await _held(router, OTHER_ROUTE), await _held(router, ROUTE)) == ("two", None)


@pytest.mark.parametrize(
    "respelled", [ROUTE + "/", ROUTE.upper().replace("HTTPS://EXAMPLE.COM", "https://example.com")]
)
async def test_two_spellings_of_one_hash_route_are_not_told_apart_when_one_is_missing(
    fake_extract_provider: Any, build: Build, respelled: str
) -> None:
    router = _answers(build("fake"), [(ROUTE, "either")], failed=(respelled,))
    await of(router.extract([respelled, ROUTE]))

    assert (await _held(router, ROUTE), await _held(router, respelled)) == (None, None)


@pytest.mark.parametrize("asked", [[ROUTE, OTHER_ROUTE], [ROUTE, HOME], [HOME, ROUTE]])
@pytest.mark.parametrize(("count", "failed"), [(1, ()), (2, ()), (1, (ROUTE,))])
async def test_pages_that_lost_their_hash_route_are_stored_for_no_url(
    fake_extract_provider: Any, build: Build, asked: list[str], count: int, failed: tuple[str, ...]
) -> None:
    router = _answers(build("fake"), [(HOME, "first"), (HOME, "second")][:count], failed=failed)
    await of(router.extract(asked))

    assert [await _held(router, url) for url in asked] == [None, None]


async def test_a_lone_hash_route_is_stored_though_the_vendor_drops_it(fake_extract_provider: Any, build: Build) -> None:
    router = _answers(build("fake"), [(HOME, "route")])
    await of(router.extract(ROUTE))

    assert (await _held(router, ROUTE), await _held(router, HOME)) == ("route", None)


async def test_a_url_with_no_key_is_fetched_live_beside_the_cached_ones(
    fake_extract_provider: Any, build: Build
) -> None:
    router = build("fake")
    await of(router.extract(A))
    pages = (await of(router.extract(["https://example.com\\Docs", A]))).documents

    assert [(page.cache.status, page.cache.reason) for page in pages] == [("bypass", "unkeyable"), ("hit", None)]
