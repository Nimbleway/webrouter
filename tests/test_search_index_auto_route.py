"""``auto`` and a search's ``index``: the general web after the index walk, and a routed walk."""

from __future__ import annotations

import pytest

from tests._search_index_fakes import Sent, built, search_with, sent_fixture  # noqa: F401
from web_router import AsyncWebRouter, ProviderError, UnsupportedParameterError, WebRouter
from web_router.providers._deadline import call_budget, call_deadline
from web_router.providers.auto import AutoProvider
from web_router.providers.exa import ExaProvider
from web_router.types import SearchRequest
from web_router.types_errors import ERROR_KIND_TIMEOUT


def test_auto_searches_the_general_web_when_every_index_member_fails(sent: Sent) -> None:
    sent.failing = {"exa"}

    response = search_with(chain=["exa", "nimble"], index="people")

    assert sent.calls == [
        ("exa", built("exa") | {"category": "people"}),
        ("exa", built("exa")),
        ("nimble", built("nimble")),
    ]
    assert (response.provider, response.index) == ("nimble", None)


def test_auto_searches_the_general_web_when_no_member_has_the_index(sent: Sent) -> None:
    response = search_with(chain=["nimble", "tavily"], index="people", max_results=3)

    assert sent.calls == [("nimble", built("nimble", max_results=3))]
    assert (response.provider, response.index) == ("nimble", None)


def test_auto_searches_the_general_web_when_the_only_member_refuses_an_option_its_index_cannot_take(
    sent: Sent,
) -> None:
    response = search_with(chain=["nimble"], index="company", provider_options={"include_answer": True})

    assert sent.calls == [("nimble", built("nimble", provider_options={"include_answer": True}))]
    assert (response.provider, response.index) == ("nimble", None)


def test_the_general_web_after_a_routed_index_walk_tries_members_the_route_left_out(sent: Sent) -> None:
    from web_router.routing.attempts import CallRoute, call_route

    sent.failing = {"tavily"}

    with call_route(CallRoute(order={"search": ["tavily"]})):
        response = search_with(chain=["perplexity", "tavily"], index="finance")

    assert sent.names == ["tavily", "tavily", "perplexity"]
    assert (response.provider, response.index) == ("perplexity", None)


def test_the_general_web_keeps_out_a_member_the_route_left_out_after_the_router_set_a_depth_it_cannot_serve(
    sent: Sent,
) -> None:
    from web_router.routing.attempts import CallRoute, call_route

    sent.failing = {"exa"}

    with (
        call_route(CallRoute(order={"search": ["exa"]}, router_params=frozenset({"search_depth"}))),
        pytest.raises(ProviderError),
    ):
        search_with(chain=["exa", "nimble"], index="academic", search_depth="deep")

    assert sent.names == ["exa", "exa"]


def test_an_only_backend_cooling_down_after_timeouts_goes_straight_to_the_general_web(sent: Sent) -> None:
    with WebRouter(provider_config={"auto": {"chain": ["exa"]}}) as router:
        for _ in range(3):
            router._runtime.cooldowns.note("exa", ProviderError("exa", "timed out", kind=ERROR_KIND_TIMEOUT))
        response = router.search("ai labs", index="people", data_apis=False)

    assert sent.calls == [("exa", built("exa"))]
    assert (response.provider, response.index) == ("exa", None)


@pytest.mark.parametrize(("throttled", "waited_for"), [(True, True), (False, False)])
def test_an_index_is_waited_for_when_the_only_backend_left_for_the_general_web_is_throttled(
    sent: Sent, monkeypatch: pytest.MonkeyPatch, throttled: bool, waited_for: bool
) -> None:
    from web_router.routing.attempts import CallRoute, call_route

    allowed: list[float] = []
    send = ExaProvider._search
    monkeypatch.setattr(ExaProvider, "_search", lambda *args: allowed.append(call_budget(60)) or send(*args))
    with (
        WebRouter(provider_config={"auto": {"chain": ["exa", "nimble"]}}, hop_timeout=5) as router,
        call_route(CallRoute(could_run=lambda attempt: attempt.provider != "exa")),
    ):
        if throttled:
            throttle = ProviderError("nimble", "slow down")
            throttle.status_code = 429
            router._runtime.cooldowns.note("nimble", throttle)
        assert router.search("ai labs", index="people", data_apis=False).index == "people"
    assert [seconds > 5 for seconds in allowed] == [waited_for]


def test_the_index_walk_knows_the_backends_of_the_general_web_that_follows() -> None:
    from web_router.routing.attempts import CallRoute, call_route

    with call_route(CallRoute(order={"search": ["exa"]})):
        walk = _auto()._first(SearchRequest(query="q", index="people"))
    assert [[name for _, name, _ in order] for order in (walk.order, walk.followed)] == [["exa"], ["exa", "nimble"]]


def test_an_index_is_searched_when_no_backend_serves_the_general_web(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuses(*_: object) -> None:
        raise UnsupportedParameterError("auto", ["index"])

    auto = _auto()
    monkeypatch.setattr(auto, "_plain", refuses)
    walk = auto._first(SearchRequest(query="q", index="people"))
    assert ([name for _, name, _ in walk.order], walk.followed) == (["exa"], [])


def _auto() -> AutoProvider:
    provider = WebRouter(provider_config={"auto": {"chain": ["exa", "nimble"]}}).get_provider("auto")
    assert isinstance(provider, AutoProvider)
    return provider


def test_the_last_index_member_after_an_empty_answer_runs_despite_a_cooldown_after_timeouts(sent: Sent) -> None:
    from web_router.constants_production import TIMEOUT_COOLDOWN_AFTER

    sent.empty = {"nimble"}

    with WebRouter("auto", provider_config={"auto": {"chain": ["nimble", "exa"]}}) as router:
        for _ in range(TIMEOUT_COOLDOWN_AFTER):
            router._runtime.cooldowns.note("exa", ProviderError("exa", "read timed out", kind=ERROR_KIND_TIMEOUT))
        response = router.search("ai labs", data_apis=False, index="news")

    assert sent.names == ["nimble", "exa"]
    assert (response.provider, response.index) == ("exa", "news")


async def test_the_last_index_member_after_an_empty_answer_has_no_hop_cap(sent: Sent) -> None:
    sent.empty = {"nimble"}
    sent.late = {"exa": 0.7}
    config = {"auto": {"chain": ["nimble", "exa"]}}

    async with AsyncWebRouter("auto", provider_config=config, hop_timeout=0.5) as router:
        response = await router.search("ai labs", data_apis=False, index="news")

    assert sent.names == ["nimble", "exa"]
    assert (response.provider, response.index, len(response.results)) == ("exa", "news", 1)


async def test_async_auto_returns_the_empty_index_answer_it_holds_when_the_deadline_cuts_the_next_member_off(
    sent: Sent,
) -> None:
    sent.empty = {"nimble"}
    sent.late = {"exa": 30}
    config = {"auto": {"chain": ["nimble", "exa"]}}

    async with AsyncWebRouter("auto", provider_config=config, hop_timeout=False) as router:
        with call_deadline(0.5):
            response = await router.search("ai labs", data_apis=False, index="news")

    assert sent.names == ["nimble", "exa"]
    assert (response.provider, response.index, response.results) == ("nimble", "news", [])


def test_a_vendor_key_that_selects_another_index_is_refused_before_the_router_is_shown_the_query(sent: Sent) -> None:
    from tests.candidates_helpers import Shown
    from web_router import WebRouter
    from web_router.exceptions_typed import InvalidParameterError

    router = Shown()

    with (
        WebRouter(provider_config={"auto": {"chain": ["tavily"]}}, router=router) as web,
        pytest.raises(InvalidParameterError, match="topic"),
    ):
        web.search("ai labs", data_apis=False, index="finance", provider_options={"topic": "news"})

    assert (router.reqs, sent.calls) == ([], [])


def test_an_index_fallback_is_metered_at_the_general_web_price(sent: Sent) -> None:
    fell_back = search_with(chain=["nimble"], index="code", recency="week")
    indexed = search_with(chain=["nimble"], index="code")

    assert (fell_back.index, indexed.index) == (None, "code")
    assert (fell_back.cost_usd, indexed.cost_usd) == (0.005, 0.0011)
