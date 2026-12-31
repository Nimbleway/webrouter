"""A search whose result count or depth an attached router set is not stored: its response would be served to calls
that left the option open."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from typing import Any

import pytest

from tests._search_index_fakes import Sent, sent_fixture  # noqa: F401  real adapters, on a stub transport
from tests.cache._routers import Build, Q, of
from tests.conftest import FakeProvider
from web_router import SearchResponse, SearchResult, WebRouter
from web_router.cache import Cache
from web_router.registry import register_provider, unregister_provider
from web_router.routing import RouteDecision

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests
AUTO = {"provider_config": {"auto": {"chain": ["full"]}}}


class Chooses:
    """A router that sets ``options`` on every search, and counts how often it is asked."""

    timeout_s = 30.0  # nothing here is timed

    def __init__(self, **options: Any) -> None:
        self.options = options
        self.asked = 0

    def route(self, request: Any) -> RouteDecision:
        self.asked += 1
        return RouteDecision(params={"search": self.options})


@pytest.fixture
def vendor() -> Iterator[list[tuple[int | None, str | None]]]:
    """``full`` returns as many results as it is asked for, else 10; the count and depth of each live search."""
    live: list[tuple[int | None, str | None]] = []

    class Full(FakeProvider):
        name = "full"

        def _respond(self, request: Any) -> SearchResponse:
            live.append((request.max_results, request.search_depth))
            found = [SearchResult(url=f"https://example.com/{n}", title="T") for n in range(request.max_results or 10)]
            return SearchResponse(provider="full", query=request.query, results=found)

    register_provider("full", Full)
    yield live
    unregister_provider("full")


def said(response: Any) -> tuple[int, str]:
    return len(response.results), response.cache.status


@pytest.mark.parametrize("options", [{"max_results": 2}, {"search_depth": "lite"}], ids=["count", "depth"])
async def test_a_response_whose_options_a_router_set_serves_no_other_call(
    vendor: Any, build: Build, options: dict[str, Any]
) -> None:
    choosing = Chooses(**options)
    router = build("auto", router={"router": choosing, **AUTO})
    unrouted = type(router)("auto", cache=router.cache, **AUTO)
    short = (options.get("max_results", 10), "miss")

    assert [said(await of(router.search(Q))) for _ in range(2)] == [short, short]
    assert said(await of(router.search(Q, provider="full"))) == (10, "miss")
    assert said(await of(unrouted.search(Q))) == (10, "hit")
    assert said(await of(router.search(Q))) == (10, "hit"), "a full response to the same call serves the routed one"
    assert choosing.asked == 2, "a hit asks no router"
    assert vendor == [(options.get("max_results"), options.get("search_depth"))] * 2 + [(None, None)]


async def test_a_forced_refresh_that_is_not_stored_leaves_the_earlier_entry(vendor: Any, build: Build) -> None:
    """0.21.0 stored a response whose options a router set, and ``max_age=0`` does not replace it."""
    router = build("auto", router={"router": Chooses(max_results=7, search_depth="deep"), **AUTO})
    found = [SearchResult(url=f"https://example.com/{n}", title="T") for n in range(2)]
    old, cache = SearchResponse(provider="full", query=Q, results=found), router.cache
    if isinstance(router, WebRouter):
        cache.store(cache.lookup("search", {"query": Q}), old, "full")
    else:
        await cache.astore(await cache.alookup("search", {"query": Q}), old, "full")

    calls = [await of(router.search(Q, **options)) for options in ({}, {"max_age": 0}, {})]

    assert [said(call) for call in calls] == [(2, "hit"), (7, "miss"), (2, "hit")]
    assert vendor == [(7, "deep")]


async def test_a_router_that_sets_only_what_the_caller_set_caches_as_before(vendor: Any, build: Build) -> None:
    choosing = Chooses(max_results=2)
    router = build("auto", router={"router": choosing, **AUTO})
    calls = [await of(router.search(Q, max_results=5)) for _ in range(2)]

    assert [said(call) for call in calls] == [(5, "miss"), (5, "hit")]
    assert choosing.asked == 1


async def test_a_slow_store_does_not_use_up_the_timeout_of_a_routed_call(
    vendor: Any, build: Build, monkeypatch: pytest.MonkeyPatch
) -> None:
    router = build("auto", router={"router": Chooses(search_depth="lite"), **AUTO})
    store, reads = router.cache.cache_store, []
    get_many = store.get_many

    def slow(keys: Any) -> Any:
        reads.append(keys)
        time.sleep(0.6)
        return get_many(keys)

    async def aslow(keys: Any) -> Any:
        reads.append(keys)
        await asyncio.sleep(0.6)
        return await get_many(keys)

    monkeypatch.setattr(store, "get_many", slow if isinstance(router, WebRouter) else aslow)
    response = await of(router.search(Q, timeout=0.5))

    assert (said(response), len(reads)) == ((10, "miss"), 1)


async def test_a_router_inside_a_custom_backend_does_not_stop_the_outer_call_being_stored(
    sent: Sent, build: Build
) -> None:
    """The decision on such a response is the inner router's, so only the call's own router may stop the storing."""

    class Mode(Chooses):
        route_modes = True

        def route(self, request: Any) -> RouteDecision:
            return RouteDecision(attempts=["search:exa:lite"], params={"search": self.options})

    chain = {"provider_config": {"auto": {"chain": ["exa", "tavily"]}}}
    inner = build("auto", router={"router": Mode(search_depth="deep"), **chain})

    class Wraps(FakeProvider):
        name = "wraps"

        def _search(self, request: Any) -> Any:
            return inner.search(request.query, max_age=0)

        async def _asearch(self, request: Any) -> Any:
            return await inner.search(request.query, max_age=0)

    register_provider("wraps", Wraps)
    try:
        outer = build("wraps")
        calls = [await of(outer.search(Q)) for _ in range(2)]
    finally:
        unregister_provider("wraps")

    assert calls[0].decision.params == {"search_depth": "deep"}  # the inner router's
    assert ([call.cache.status for call in calls], sent.names) == (["miss", "hit"], ["exa"])


async def test_a_response_not_stored_still_says_a_check_refused_the_stored_one(vendor: Any, build: Build) -> None:
    unrouted = build("auto", router=AUTO)
    await of(unrouted.search(Q))
    refusing = Cache(unrouted.cache.cache_store, checks=(lambda entry, params: False,))
    router = type(unrouted)("auto", cache=refusing, router=Chooses(max_results=2), **AUTO)

    assert (await of(router.search(Q))).cache.reason == "governance"
    assert said(await of(unrouted.search(Q))) == (10, "hit"), "the refused entry is left as it was"
