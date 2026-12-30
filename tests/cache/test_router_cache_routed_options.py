"""An option an attached router set is keyed as if the caller had set it, so its response serves only calls that send
the same one."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from tests._search_index_fakes import Sent, sent_fixture  # noqa: F401  real adapters, on a stub transport
from tests.cache._routers import Build, Q, of
from tests.conftest import FakeProvider
from web_router import Budget, BudgetExceededError, SearchResponse, SearchResult
from web_router.registry import register_provider, unregister_provider
from web_router.routing import RouteDecision

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests
AUTO = {"provider_config": {"auto": {"chain": ["full"]}}}
COUNT = {"max_results": 2}
BOTH = {**COUNT, "search_depth": "lite"}


class Chooses:
    """A router that sets ``options`` on every search, or fails when they are None, and counts how often it is asked."""

    timeout_s = 30.0  # nothing here is timed

    def __init__(self, **options: Any) -> None:
        self.options: dict[str, Any] | None = options
        self.asked = 0

    def route(self, request: Any) -> RouteDecision:
        self.asked += 1
        if self.options is None:
            raise RuntimeError("down")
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


@pytest.mark.parametrize("options", [COUNT, {"search_depth": "lite"}], ids=["count", "depth"])
async def test_only_a_call_that_sends_the_same_options_is_served_them(
    vendor: Any, build: Build, options: dict[str, Any]
) -> None:
    choosing = Chooses(**options)
    router = build("auto", router={"router": choosing, **AUTO})
    unrouted = type(router)("auto", cache=router.cache, **AUTO)
    count = options.get("max_results", 10)

    assert said(await of(router.search(Q))) == (count, "miss")
    assert said(await of(router.search(Q))) == (count, "hit")
    assert said(await of(unrouted.search(Q, **options))) == (count, "hit")
    assert choosing.asked == 2, "a hit on what a router chose takes asking it"
    assert said(await of(router.search(Q, provider="full"))) == (10, "miss")
    assert said(await of(unrouted.search(Q))) == (10, "hit")
    assert said(await of(router.search(Q))) == (10, "hit"), "the call as made is looked up first"
    assert choosing.asked == 2
    assert vendor == [(options.get("max_results"), options.get("search_depth")), (None, None)]


async def test_a_router_that_chooses_otherwise_is_not_served_its_earlier_choice(vendor: Any, build: Build) -> None:
    choosing = Chooses(search_depth="lite")
    router = build("auto", router={"router": choosing, **AUTO})
    await of(router.search(Q))

    choosing.options = {"search_depth": "deep"}
    assert (await of(router.search(Q))).cache.status == "miss"
    choosing.options = None  # it fails, and the call runs with no option of its own
    assert (await of(router.search(Q))).cache.status == "miss"

    assert vendor == [(None, "lite"), (None, "deep"), (None, None)]


async def test_a_router_that_sets_no_open_option_is_not_asked_on_a_hit_nor_the_store_twice(
    vendor: Any, build: Build, monkeypatch: pytest.MonkeyPatch
) -> None:
    choosing = Chooses(max_results=2)
    router = build("auto", router={"router": choosing, **AUTO})
    store, reads = router.cache.cache_store, []
    get_many = store.get_many
    monkeypatch.setattr(store, "get_many", lambda keys: reads.append(keys) or get_many(keys))
    calls = [await of(router.search(Q, max_results=5)) for _ in range(2)]

    assert [said(call) for call in calls] == [(5, "miss"), (5, "hit")]
    assert (choosing.asked, len(reads)) == (1, 2)


async def test_max_age_0_replaces_what_the_router_chose(vendor: Any, build: Build) -> None:
    router = build("auto", router={"router": Chooses(**BOTH), **AUTO})
    calls = [await of(router.search(Q, max_age=age)) for age in (None, 0, None)]

    assert [(c.cache.status, c.cache.reason) for c in calls] == [("miss", None), ("miss", "max_age_0"), ("hit", None)]


async def test_a_hit_on_what_the_router_chose_costs_nothing_and_carries_this_calls_decision(
    sent: Sent, build: Build, tmp_path: Any
) -> None:
    router = build("auto", router={"router": Chooses(**COUNT), "provider_config": {"auto": {"chain": ["exa"]}}})
    log, shared = router.log_spend(tmp_path / "spend.jsonl"), router.budget(Budget(max_cost_usd=0.1))
    live, hit = await of(shared.search(Q)), await of(shared.search("NVIDIA Q3 earnings"))

    assert (hit.cache.status, hit.query, hit.cost_usd, hit.cost_source) == ("hit", "NVIDIA Q3 earnings", 0.0, "cached")
    assert hit.decision.params == COUNT and hit.decision.decision_id != live.decision.decision_id
    assert [entry.cost_source == "cached" for entry in log.entries()] == [False, True]
    assert shared.status().spent_usd == live.cost_usd > 0
    assert sent.names == ["exa"]


async def test_a_budget_that_admits_no_vendor_refuses_a_call_before_its_router_is_asked(
    vendor: Any, build: Build
) -> None:
    router = build("auto", router={"router": Chooses(**BOTH), **AUTO})
    await of(router.search(Q))

    with pytest.raises(BudgetExceededError):
        await of(router.search(Q, budget=Budget(max_cost_usd=0.0)))
    assert len(vendor) == 1


@pytest.mark.parametrize("reads", [0, 1], ids=["first read", "second read"])
async def test_a_store_that_fails_is_not_asked_again_in_the_same_call(
    vendor: Any, build: Build, monkeypatch: pytest.MonkeyPatch, reads: int
) -> None:
    """A routed miss reads the store for the call as made, then for the options the router set."""
    router = build("auto", router={"router": Chooses(**BOTH), **AUTO})
    store, touched = router.cache.cache_store, []
    get_many = store.get_many

    def failing(*args: Any) -> Any:
        touched.append(args)
        if len(touched) > reads:
            raise OSError("down")
        return get_many(*args)

    for method in ("get_many", "set"):
        monkeypatch.setattr(store, method, failing)
    response = await of(router.search(Q))

    assert (response.cache.reason, len(response.results), len(touched)) == ("store_error", 2, reads + 1)


@pytest.mark.parametrize("failing", [False, True], ids=["mode answers", "mode fails"])
async def test_a_search_is_stored_under_the_depth_the_router_set_only_when_it_ran_at_it(
    sent: Sent, build: Build, failing: bool
) -> None:
    """The vendor mode a router chose replaces the depth it set; the next vendor runs at that depth."""

    class Mode(Chooses):
        route_modes = True

        def route(self, request: Any) -> RouteDecision:
            return RouteDecision(attempts=["search:exa:lite"], params={"search": {"search_depth": "deep"}})

    if failing:
        sent.failing.add("exa")
    router = build("auto", router={"router": Mode(), "provider_config": {"auto": {"chain": ["exa", "tavily"]}}})
    first = await of(router.search(Q))
    deep = await of(router.search(Q, search_depth="deep", provider="tavily"))

    assert first.decision.attempts[0].mode == "lite"
    assert deep.cache.status == ("hit" if failing else "miss")
