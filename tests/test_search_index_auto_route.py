"""``auto`` and a search's ``index``: the general web after the index walk, and a routed walk."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from tests._search_index_fakes import Sent, built, search_with, sent_fixture  # noqa: F401
from web_router import AsyncWebRouter, ProviderError
from web_router.providers._deadline import call_deadline
from web_router.providers.exa import ExaProvider
from web_router.types import SearchRequest, SearchResponse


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


def test_no_member_of_the_index_walk_is_the_chains_last_before_an_empty_answer() -> None:
    from web_router.providers._attempt_loop import Walk, _last
    from web_router.providers._attempt_step import Tried

    walk = Walk(
        tool="search",
        owner="auto",
        member=lambda _: None,
        method="search",
        order=[(0, "exa", None)],
        exhausted=lambda *_: None,
    )

    assert _last(walk, Tried(), 0)
    assert not _last(replace(walk, followed=True), Tried(), 0)


def test_the_last_index_member_after_an_empty_answer_runs_despite_a_cooldown_after_timeouts(sent: Sent) -> None:
    from web_router import WebRouter
    from web_router.constants_production import TIMEOUT_COOLDOWN_AFTER
    from web_router.types_errors import ERROR_KIND_TIMEOUT

    sent.empty = {"nimble"}

    with WebRouter("auto", provider_config={"auto": {"chain": ["nimble", "exa"]}}) as router:
        for _ in range(TIMEOUT_COOLDOWN_AFTER):
            router._runtime.cooldowns.note("exa", ProviderError("exa", "read timed out", kind=ERROR_KIND_TIMEOUT))
        response = router.search("ai labs", data_apis=False, index="news")

    assert sent.names == ["nimble", "exa"]
    assert (response.provider, response.index) == ("exa", "news")


async def test_the_last_index_member_after_an_empty_answer_has_no_hop_cap(
    sent: Sent, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = ExaProvider._asearch

    async def _slow(self: ExaProvider, request: SearchRequest) -> SearchResponse:
        await asyncio.sleep(0.7)
        return await answers(self, request)

    monkeypatch.setattr(ExaProvider, "_asearch", _slow)
    sent.empty = {"nimble"}
    config = {"auto": {"chain": ["nimble", "exa"]}}

    async with AsyncWebRouter("auto", provider_config=config, hop_timeout=0.5) as router:
        response = await router.search("ai labs", data_apis=False, index="news")

    assert sent.names == ["nimble", "exa"]
    assert (response.provider, response.index, len(response.results)) == ("exa", "news", 1)


async def test_async_auto_returns_the_empty_index_answer_it_holds_when_the_deadline_cuts_the_next_member_off(
    sent: Sent, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _hangs(self: ExaProvider, request: SearchRequest) -> SearchResponse:
        await asyncio.sleep(30)
        raise AssertionError("cut off before this")

    monkeypatch.setattr(ExaProvider, "_asearch", _hangs)
    sent.empty = {"nimble"}
    config = {"auto": {"chain": ["nimble", "exa"]}}

    async with AsyncWebRouter("auto", provider_config=config, hop_timeout=False) as router:
        with call_deadline(0.5):
            response = await router.search("ai labs", data_apis=False, index="news")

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
