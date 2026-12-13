"""``auto`` and a search's ``index``: the members that have it first, then the general web."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from web_router import AsyncWebRouter, ProviderError, SearchResponse
from web_router.providers.exa import ExaProvider
from web_router.types import SearchRequest

pytest.importorskip("nimble_python", reason="nimble extra not installed")
pytest.importorskip("tavily", reason="tavily extra not installed")

from tests._search_index_fakes import BACKENDS, Sent, built, search_with, sent_fixture  # noqa: F401


def test_auto_serves_an_index_from_the_first_member_that_has_it(sent: Sent) -> None:
    response = search_with(index="company")

    assert sent.calls == [("exa", built("exa") | {"category": "company"})]
    assert (response.provider, response.index) == ("exa", "company")


def test_auto_moves_to_the_next_index_member_when_one_fails(sent: Sent) -> None:
    sent.failing = {"exa"}

    response = search_with(index="news")

    assert sent.names == ["exa", "tavily"]
    assert (response.provider, response.index) == ("tavily", "news")


def test_auto_passes_over_a_member_whose_index_refuses_an_option_asked_for(sent: Sent) -> None:
    response = search_with(index="people", exclude_domains=["spam.com"])

    assert sent.names == ["perplexity"]
    assert (response.provider, response.index) == ("perplexity", "people")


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


def test_auto_without_an_index_still_raises_when_every_member_fails(sent: Sent) -> None:
    sent.failing = {"exa", "nimble"}

    with pytest.raises(ProviderError):
        search_with(chain=["exa", "nimble"])

    assert sent.names == ["exa", "nimble"]


async def test_the_async_router_does_the_same(sent: Sent) -> None:
    sent.failing = {"exa"}
    config = {"auto": {"chain": ["exa", "nimble"]}}

    async with AsyncWebRouter("auto", provider_config=config) as router:
        served = await router.search("ai labs", data_apis=False, index="academic")
        fallen_back = await router.search("ai labs", data_apis=False, index="people")
    async with AsyncWebRouter("perplexity") as router:
        named = await router.search("ai labs", data_apis=False, index="people")

    assert (served.provider, served.index) == ("nimble", "academic")
    assert (fallen_back.provider, fallen_back.index) == ("nimble", None)
    assert (named.provider, named.index) == ("perplexity", "people")


def test_auto_stops_on_a_failure_that_ends_the_chain_without_a_second_walk(sent: Sent) -> None:
    from web_router.types_errors import CHAIN_STOPPING_KINDS

    sent.failing = {"exa"}
    sent.failing_kind = sorted(CHAIN_STOPPING_KINDS)[0]

    with pytest.raises(ProviderError):
        search_with(chain=["exa", "nimble"], index="people")

    assert sent.names == ["exa"]


def test_auto_returns_an_empty_index_answer_without_searching_the_general_web(
    sent: Sent, monkeypatch: pytest.MonkeyPatch
) -> None:
    def empty(self: Any, request: SearchRequest) -> SearchResponse:
        sent.calls.append((self.name, self._build_payload(request)))
        return SearchResponse(provider=self.name, query=request.query)

    monkeypatch.setattr(ExaProvider, "_search", empty)

    response = search_with(chain=["exa", "tavily"], index="company")

    assert sent.names == ["exa"]
    assert (response.provider, response.index, response.results) == ("exa", "company", [])


def test_auto_passes_over_a_pinned_member_its_index_refuses_and_asks_the_next(sent: Sent) -> None:
    response = search_with(chain=["nimble:fast", "exa"], index="news")

    assert sent.names == ["exa"]
    assert (response.provider, response.index) == ("exa", "news")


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


def test_no_member_of_the_index_walk_is_the_chains_last() -> None:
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


async def test_async_auto_stops_on_a_failure_that_ends_the_chain_without_a_second_walk(sent: Sent) -> None:
    from web_router.types_errors import CHAIN_STOPPING_KINDS

    sent.failing = {"exa"}
    sent.failing_kind = sorted(CHAIN_STOPPING_KINDS)[0]
    config = {"auto": {"chain": ["exa", "nimble"]}}

    async with AsyncWebRouter("auto", provider_config=config) as router:
        with pytest.raises(ProviderError):
            await router.search("ai labs", data_apis=False, index="people")

    assert sent.names == ["exa"]


async def test_async_auto_without_an_index_walks_the_chain_once_when_every_member_fails(sent: Sent) -> None:
    sent.failing = {"exa", "nimble"}
    config = {"auto": {"chain": ["exa", "nimble"]}}

    async with AsyncWebRouter("auto", provider_config=config) as router:
        with pytest.raises(ProviderError):
            await router.search("ai labs", data_apis=False)

    assert sent.names == ["exa", "nimble"]


def test_auto_returns_the_first_empty_index_answer_without_asking_another_index_member(
    sent: Sent, monkeypatch: pytest.MonkeyPatch
) -> None:
    def empty(self: Any, request: SearchRequest) -> SearchResponse:
        sent.calls.append((self.name, self._build_payload(request)))
        return SearchResponse(provider=self.name, query=request.query)

    monkeypatch.setattr(ExaProvider, "_search", empty)

    response = search_with(chain=["exa", "nimble"], index="company")

    assert sent.names == ["exa"]
    assert (response.provider, response.index, response.results) == ("exa", "company", [])


def test_the_general_web_after_a_routed_index_walk_keeps_out_a_member_the_route_left_out(sent: Sent) -> None:
    from web_router.routing.attempts import CallRoute, call_route

    sent.failing = {"exa"}

    with call_route(CallRoute(order={"search": ["exa"]})), pytest.raises(ProviderError):
        search_with(chain=["exa", "tavily"], index="news")

    assert sent.names == ["exa", "exa"]


def test_auto_refuses_a_vendor_key_that_selects_another_index_before_sending_anything(sent: Sent) -> None:
    from web_router.exceptions_typed import InvalidParameterError

    with pytest.raises(InvalidParameterError, match="topic"):
        search_with(chain=["tavily"], index="finance", provider_options={"topic": "news"})

    assert sent.calls == []


def test_auto_passes_over_a_member_whose_index_refuses_a_vendor_option_and_asks_the_next(sent: Sent) -> None:
    response = search_with(chain=["nimble", "exa"], index="company", provider_options={"include_answer": True})

    assert sent.names == ["exa"]
    assert (response.provider, response.index) == ("exa", "company")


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
