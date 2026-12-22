"""What a router's cache does on both routers alike: the vendor each entry names, failures kept, and what is logged."""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from tests.conftest import FakeExtractProvider, FakeProvider
from web_router import (
    AsyncWebRouter,
    ConfigurationError,
    ExtractedDocument,
    ExtractFailure,
    ExtractResponse,
    GovernanceUnavailable,
    GovernanceViolation,
    InvalidParameterError,
    WebRouter,
)
from web_router.cache import AsyncMemoryCacheStore, Cache, MemoryCacheStore
from web_router.cache.served import request_params
from web_router.constants_extract import MSG_EXTRACT_RAW_PDF
from web_router.exceptions import DeadlineExceededError
from web_router.exceptions_budget import BudgetExceededError
from web_router.registry import (
    register_extract_provider,
    register_provider,
    unregister_extract_provider,
    unregister_provider,
)
from web_router.routing import Attempt, Deny, attempt_hooks

A, B, C = "https://example.com/a", "https://example.com/b", "https://example.com/c"
PDF = "https://example.com/report.pdf"
Q = "nvidia q3 earnings"

Build = Callable[..., Any]

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests


async def _of(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


@pytest.fixture(params=[False, True], ids=["sync", "async"])
def build(request: pytest.FixtureRequest) -> Build:
    """A router over a :class:`Cache` in memory, sync or async."""

    def _build(provider: str, *, router: dict[str, Any] | None = None, **cache: Any) -> Any:
        if request.param:
            return AsyncWebRouter(provider, cache=Cache(AsyncMemoryCacheStore(), **cache), **(router or {}))
        return WebRouter(provider, cache=Cache(MemoryCacheStore(), **cache), **(router or {}))

    return _build


def _reads(name: str, *only: str) -> type[FakeExtractProvider]:
    """A backend that reads the URLs in ``only``, or every URL when none is named, and reports the rest failed."""

    class Reads(FakeExtractProvider):
        batches_urls = True

        def _respond(self, request: Any, urls: list[str]) -> ExtractResponse:
            self.calls.append(list(urls))
            read = [url for url in urls if not only or url in only]
            return ExtractResponse(
                provider=name,
                documents=[ExtractedDocument(url=u, content=f"{name} read " * 9, format="markdown") for u in read],
                failures=[ExtractFailure(url=u, error="HTTP 503", status_code=503) for u in urls if u not in read],
            )

    Reads.name = name
    return Reads


@pytest.fixture
def members() -> Iterator[None]:
    made = {"first": _reads("first", A), "second": _reads("second"), "parser": _reads("parser", PDF)}
    for name, member in made.items():
        register_extract_provider(name, member)
    yield
    for name in made:
        unregister_extract_provider(name)


AUTO = {"provider_config": {"auto": {"chain": ["first", "second"], "document_parser": "parser"}}}


async def test_each_page_auto_merges_is_stored_under_the_vendor_that_read_it(members: None, build: Build) -> None:
    router = build("auto", router=AUTO, per_vendor=True)
    await _of(router.extract([A, B, PDF]))
    again = await _of(router.extract([A, B, PDF]))
    theirs = await _of(router.extract(B, provider="second"))
    pinned = await _of(router.extract(A, provider="second"))

    assert [page.cache.vendor for page in again.documents] == ["first", "second", "parser"]
    assert theirs.documents[0].cache.status == "hit"
    assert pinned.documents[0].cache.status == "miss" and pinned.documents[0].content.startswith("second")


async def test_a_page_auto_passed_over_never_names_the_vendor_of_the_one_it_kept(members: None, build: Build) -> None:
    router = build("auto", router=AUTO)
    first = router.get_extract_provider("auto")._member(0)
    junk = ExtractedDocument(url=A, content="%PDF-1.7", format="markdown", warnings=[MSG_EXTRACT_RAW_PDF])
    first._respond = lambda request, urls: ExtractResponse(provider="first", documents=[junk])
    live = await _of(router.extract(A))
    hit = await _of(router.extract(A))

    assert live.documents[0].content.startswith("second")
    assert (hit.documents[0].cache.status, hit.documents[0].cache.vendor) == ("hit", "second")


async def test_a_page_two_vendors_read_alike_names_the_one_auto_kept(members: None, build: Build) -> None:
    router = build("auto", router=AUTO)
    chain = router.get_extract_provider("auto")
    elsewhere = ExtractedDocument(url="https://elsewhere.test/", content="Another site. " * 9, format="markdown")
    for position, name in enumerate(("first", "second")):  # an off-site page is passed over while a member is left
        answer = ExtractResponse(provider=name, documents=[elsewhere])
        chain._member(position)._respond = lambda request, urls, answer=answer: answer
    await _of(router.extract(A))
    hit = await _of(router.extract(A))

    assert (hit.documents[0].cache.status, hit.documents[0].cache.vendor) == ("hit", "second")


async def test_a_pinned_call_is_served_only_its_vendors_response(build: Build) -> None:
    other = type("Other", (FakeProvider,), {"name": "other"})
    register_provider("fake", FakeProvider)
    register_provider("other", other)
    try:
        router = build("fake", per_vendor=True)
        await _of(router.search(Q))
        theirs = await _of(router.search(Q, provider="other"))
        mine = await _of(router.search(Q))
    finally:
        unregister_provider("fake")
        unregister_provider("other")

    assert theirs.cache.status == "miss"
    assert (mine.cache.status, mine.cache.vendor) == ("hit", "fake")


async def test_a_stored_search_keeps_no_callers_identity(fake_provider: Any, build: Build) -> None:
    router = build("fake")
    vendor = router.get_provider("fake")
    respond = vendor._respond
    vendor._respond = lambda request: respond(request).model_copy(update={"request_id": "theirs", "raw": {"a": 1}})
    live = await _of(router.search(Q))
    store = router._cache.cache_store
    slots = getattr(store, "sync", store)._slots
    [entry] = await _of(store.get_many(list(slots)))

    assert live.request_id == "theirs"
    assert (entry.payload.request_id, entry.payload.raw) == (None, None)


async def test_every_hit_is_logged_at_zero_cost(
    fake_provider: Any, fake_extract_provider: Any, build: Build, tmp_path: Any
) -> None:
    router = build("fake")
    log = router.log_spend(tmp_path / "spend.jsonl")
    for _ in range(2):
        await _of(router.search(Q))
        await _of(router.extract(A))

    assert [entry.cost_source == "cached" for entry in log.entries()] == [False, False, True, True]


@pytest.mark.parametrize(
    "error", [DeadlineExceededError("fake", 1.0), BudgetExceededError({"fake": "price"})], ids=["deadline", "budget"]
)
async def test_the_hits_are_kept_when_the_misses_run_out_of_time_or_money(
    fake_extract_provider: Any, build: Build, error: Exception
) -> None:
    router = build("fake")
    await _of(router.extract(A))

    def routed(*args: Any) -> Any:
        raise error

    router._routed = router._arouted = routed
    response = await _of(router.extract([A, B]))

    assert response.urls == [A] and [failure.url for failure in response.failures] == [B]


async def test_each_missed_url_keeps_its_own_failure(fake_extract_provider: Any, build: Build) -> None:
    router = build("fake")
    await _of(router.extract(A))
    vendor = router.get_extract_provider("fake")
    why = {B: ("target", 404), C: ("rate_limit", 429)}
    vendor._respond = lambda request, urls: ExtractResponse(
        provider="fake",
        failures=[
            ExtractFailure(url=u, error=f"HTTP {why[u][1]}", kind=why[u][0], status_code=why[u][1]) for u in urls
        ],
    )
    response = await _of(router.extract([A, B, C]))

    assert [(f.url, f.kind, f.status_code) for f in response.failures] == [(B, *why[B]), (C, *why[C])]


async def test_a_data_apis_only_search_refuses_a_bad_max_age(fake_provider: Any, build: Build) -> None:
    router = build("fake")
    with pytest.raises(InvalidParameterError, match="max_age"):
        await _of(router.search(Q, data_apis_only=True, max_age=-1))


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
    await _of(router.search(query, data_apis=stored_with))
    await _of(router.extract(page, data_apis=stored_with))

    for asked in ({"data_apis": True}, {"data_apis": False}, {"configured_only": True}):
        hit, wanted = await _of(router.search(query, **asked)), await _of(live.search(query, max_age=0, **asked))
        found, expected = await _of(router.extract(page, **asked)), await _of(live.extract(page, max_age=0, **asked))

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


@pytest.mark.parametrize("router_type", [WebRouter, AsyncWebRouter])
@pytest.mark.parametrize("named_by", ["WEB_ROUTER_CACHE", "cache="])
@pytest.mark.parametrize("bad", ["a folder", "not a database", "under a file"])
def test_a_cache_file_that_cannot_be_opened_is_a_configuration_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, router_type: Any, named_by: str, bad: str
) -> None:
    (tmp_path / "text").write_text("not a database " * 100)
    path = str({"a folder": tmp_path, "not a database": tmp_path / "text", "under a file": tmp_path / "text/c"}[bad])
    if named_by == "WEB_ROUTER_CACHE":
        monkeypatch.setenv("WEB_ROUTER_CACHE", path)

    with pytest.raises(ConfigurationError, match=named_by):
        router_type(**({} if named_by == "WEB_ROUTER_CACHE" else {"cache": path}))


@pytest.mark.parametrize("router_type", [WebRouter, AsyncWebRouter])
def test_a_bad_redis_url_is_refused_without_showing_its_password(
    monkeypatch: pytest.MonkeyPatch, router_type: Any
) -> None:
    pytest.importorskip("redis")
    monkeypatch.setenv("WEB_ROUTER_CACHE", "redis://user:hunter2/x@localhost:6379/0")  # an unescaped slash

    with pytest.raises(ConfigurationError, match="WEB_ROUTER_CACHE") as caught:
        router_type()

    assert "hunter2" not in str(caught.value) and caught.value.__suppress_context__


async def test_a_page_from_a_refused_vendor_is_fetched_from_one_the_caller_may_use(
    members: None,
    build: Build,
) -> None:
    router = build("auto", router=AUTO)
    await _of(router.extract([A, B]))  # A is read by first, B by second

    with attempt_hooks(admit=lambda attempt: attempt.provider != "first"):
        response = await _of(router.extract([A, B]))

    assert [(page.cache.status, page.cache.reason) for page in response.documents] == [
        ("miss", "governance"),
        ("hit", None),
    ]
    assert response.documents[0].content.startswith("second")


async def test_a_pinned_call_to_a_refused_vendor_is_refused_as_with_no_cache(
    fake_provider: Any,
    build: Build,
) -> None:
    router = build("fake")
    await _of(router.search(Q))

    with attempt_hooks(admit=lambda attempt: False), pytest.raises(GovernanceViolation):
        await _of(router.search(Q))


@pytest.mark.parametrize(("answer", "error"), [(Deny("no"), GovernanceViolation), (None, GovernanceUnavailable)])
async def test_a_hook_that_stops_the_call_stops_a_hit(
    fake_provider: Any,
    fake_extract_provider: Any,
    build: Build,
    answer: Any,
    error: type[Exception],
) -> None:
    router = build("fake")
    await _of(router.search(Q))
    await _of(router.extract(A))

    with attempt_hooks(admit=lambda attempt: answer):
        with pytest.raises(error):
            await _of(router.search(Q))
        with pytest.raises(error):
            await _of(router.extract(A))


async def test_an_admitted_hit_is_served_and_the_hook_sees_its_vendor_and_url(
    members: None,
    build: Build,
) -> None:
    router = build("auto", router=AUTO)
    await _of(router.extract([A, PDF]))
    asked: list[Attempt] = []
    results: list[Any] = []

    with attempt_hooks(admit=lambda attempt: asked.append(attempt) is None, on_result=results.append):
        response = await _of(router.extract([A, PDF]))

    assert [page.cache.status for page in response.documents] == ["hit", "hit"]
    assert [(a.tool, a.provider, a.request.urls) for a in asked] == [
        ("extract", "first", [A]),
        ("extract", "parser", [PDF]),
    ]
    assert results == []
