"""``auto`` and a search's ``index``: the general web after the index walk, and a routed walk."""

from __future__ import annotations

from dataclasses import replace

import pytest

from tests._search_index_fakes import Sent, built, search_with, sent_fixture  # noqa: F401
from web_router import ProviderError, UnsupportedParameterError, WebRouter
from web_router.providers.auto import AutoProvider
from web_router.types import SearchRequest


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


def test_an_index_member_is_the_last_only_when_no_other_backend_follows() -> None:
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

    request = SearchRequest(query="q")
    assert _last(walk, Tried(), 0, request)
    assert _last(replace(walk, followed=[(0, "exa", None)]), Tried(), 0, request)
    assert not _last(replace(walk, followed=[(0, "exa", None), (1, "nimble", None)]), Tried(), 0, request)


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
