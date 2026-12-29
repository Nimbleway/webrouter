"""``auto`` and a search's ``index``: the members that have it first, then the general web."""

from __future__ import annotations

import pytest

from tests._search_index_fakes import Sent, built, search_with, sent_fixture  # noqa: F401
from web_router import AsyncWebRouter, ProviderError, WebRouter
from web_router.types_errors import ERROR_KIND_TARGET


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
    sent.failing = {"exa"}
    sent.failing_kind = ERROR_KIND_TARGET

    with pytest.raises(ProviderError):
        search_with(chain=["exa", "nimble"], index="people")

    assert sent.names == ["exa"]


def test_auto_passes_over_a_pinned_member_its_index_refuses_and_asks_the_next(sent: Sent) -> None:
    response = search_with(chain=["nimble:fast", "exa"], index="news")

    assert sent.names == ["exa"]
    assert (response.provider, response.index) == ("exa", "news")


async def test_async_auto_stops_on_a_failure_that_ends_the_chain_without_a_second_walk(sent: Sent) -> None:
    sent.failing = {"exa"}
    sent.failing_kind = ERROR_KIND_TARGET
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


def test_auto_moves_to_the_next_index_member_when_one_answers_with_nothing(sent: Sent) -> None:
    sent.empty = {"nimble"}

    response = search_with(chain=["nimble", "perplexity", "exa"], index="news")

    assert sent.names == ["nimble", "exa"]
    assert (response.provider, response.index, len(response.results)) == ("exa", "news", 1)


async def test_async_auto_moves_to_the_next_index_member_when_one_answers_with_nothing(sent: Sent) -> None:
    sent.empty = {"nimble"}
    config = {"auto": {"chain": ["nimble", "exa"]}}

    async with AsyncWebRouter("auto", provider_config=config) as router:
        response = await router.search("ai labs", data_apis=False, index="news")

    assert sent.names == ["nimble", "exa"]
    assert (response.provider, response.index) == ("exa", "news")


def test_auto_returns_the_first_empty_index_answer_when_every_index_member_is_empty(sent: Sent) -> None:
    sent.empty = {"nimble", "exa"}

    response = search_with(chain=["nimble", "perplexity", "exa"], index="company")

    assert sent.names == ["nimble", "exa"]
    assert (response.provider, response.index, response.results) == ("nimble", "company", [])


def test_auto_keeps_an_empty_index_answer_when_the_next_index_member_fails(sent: Sent) -> None:
    sent.empty = {"nimble"}
    sent.failing = {"exa"}

    response = search_with(chain=["nimble", "exa", "perplexity"], index="company")

    assert sent.names == ["nimble", "exa"]
    assert (response.provider, response.index, response.results) == ("nimble", "company", [])


def test_auto_raises_a_failure_that_ends_the_chain_after_an_empty_index_answer(sent: Sent) -> None:
    sent.empty = {"nimble"}
    sent.failing = {"exa"}
    sent.failing_kind = ERROR_KIND_TARGET

    with pytest.raises(ProviderError) as caught:
        search_with(chain=["nimble", "exa", "tavily"], index="news")

    assert (caught.value.provider, caught.value.kind) == ("exa", ERROR_KIND_TARGET)
    assert sent.names == ["nimble", "exa"]


def test_auto_stops_at_an_empty_index_answer_when_told_not_to_fall_back_on_empty(sent: Sent) -> None:
    sent.empty = {"nimble"}
    config = {"auto": {"chain": ["nimble", "exa"], "fallback_on_empty": False}}

    with WebRouter("auto", provider_config=config) as router:
        response = router.search("ai labs", data_apis=False, index="news")

    assert sent.names == ["nimble"]
    assert (response.provider, response.index, response.results) == ("nimble", "news", [])


def test_auto_refuses_a_vendor_key_that_selects_another_index_before_sending_anything(sent: Sent) -> None:
    from web_router.exceptions_typed import InvalidParameterError

    with pytest.raises(InvalidParameterError, match="topic"):
        search_with(chain=["tavily"], index="finance", provider_options={"topic": "news"})

    assert sent.calls == []


def test_auto_passes_over_a_member_whose_index_refuses_a_vendor_option_and_asks_the_next(sent: Sent) -> None:
    response = search_with(chain=["nimble", "exa"], index="company", provider_options={"include_answer": True})

    assert sent.names == ["exa"]
    assert (response.provider, response.index) == ("exa", "company")
