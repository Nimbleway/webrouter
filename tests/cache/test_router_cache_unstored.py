"""What a router's cache never keeps: a response that is not what its key says, or that a live chain passes over."""

from __future__ import annotations

from typing import Any

import pytest

from tests._search_index_fakes import Sent, sent_fixture  # noqa: F401  the backends with an index, on a stub
from tests.cache._routers import A, Build, Q, of
from web_router import AnswerResponse, ExtractedDocument, ExtractResponse, SearchResponse, SearchResult
from web_router.cache.caller import storable
from web_router.constants_extract import (
    MSG_EXTRACT_NEAR_EMPTY,
    MSG_EXTRACT_OFF_SITE,
    MSG_EXTRACT_RAW_PDF,
    MSG_EXTRACT_TRACKER_PIXEL,
)

pytestmark = pytest.mark.filterwarnings("ignore:WebRouter:RuntimeWarning")  # the sync router, run by async tests


async def test_a_search_that_fell_back_from_its_index_is_not_stored(sent: Sent, build: Build) -> None:
    router = build("auto", router={"provider_config": {"auto": {"chain": ["exa", "tavily"]}}})
    sent.failing = {"tavily"}  # the only one of the two with a finance index
    general = await of(router.search(Q, index="finance"))
    sent.failing = set()
    finance = await of(router.search(Q, index="finance"))
    again = await of(router.search(Q, index="finance"))

    assert (general.provider, general.index, general.cache.status) == ("exa", None, "miss")
    assert (finance.provider, finance.index, finance.cache.status) == ("tavily", "finance", "miss")
    assert (again.index, again.cache.status) == ("finance", "hit")


async def test_an_empty_search_is_not_stored(fake_provider: Any, build: Build) -> None:
    router = build("fake")
    found: list[SearchResult] = []
    vendor = router.get_provider("fake")
    vendor._respond = lambda request: SearchResponse(provider="fake", query=request.query, results=found)
    empty = await of(router.search(Q))
    found = [SearchResult(url=A)]
    full = await of(router.search(Q))
    again = await of(router.search(Q))

    assert empty.results == [] and [one.cache.status for one in (empty, full, again)] == ["miss", "miss", "hit"]
    assert again.urls == [A]


async def test_a_blank_page_is_not_stored(fake_extract_provider: Any, build: Build) -> None:
    router = build("fake")
    content = " \n"
    vendor = router.get_extract_provider("fake")
    vendor._respond = lambda request, urls: ExtractResponse(
        provider="fake", documents=[ExtractedDocument(url=A, content=content, format="markdown", status_code=200)]
    )
    [blank] = (await of(router.extract(A))).documents
    content = "words " * 20
    [full] = (await of(router.extract(A))).documents
    [again] = (await of(router.extract(A))).documents

    assert blank.content == " \n" and [one.cache.status for one in (blank, full, again)] == ["miss", "miss", "hit"]


async def test_a_blank_answer_is_not_stored(fake_answer_provider: Any, build: Build) -> None:
    router = build("fake")
    text = ""
    vendor = router.get_answer_provider("fake")
    vendor._answer = lambda request: AnswerResponse(provider="fake", query=request.query, answer=text)
    blank = await of(router.answer(Q))
    text = "the answer"
    full = await of(router.answer(Q))
    again = await of(router.answer(Q))

    assert blank.answer == "" and [one.cache.status for one in (blank, full, again)] == ["miss", "miss", "hit"]


@pytest.mark.parametrize(
    ("url", "content", "warning"),
    [
        (A, "%PDF-1.7 " * 9, MSG_EXTRACT_RAW_PDF),
        (A, "words " * 20, MSG_EXTRACT_TRACKER_PIXEL),
        ("https://elsewhere.test/", "Another site. " * 9, MSG_EXTRACT_OFF_SITE),
    ],
    ids=["raw pdf", "tracking pixel", "off-site"],
)
async def test_a_page_auto_tries_another_backend_for_is_not_stored(
    fake_extract_provider: Any, build: Build, url: str, content: str, warning: str
) -> None:
    router = build("fake")
    named = [] if warning == MSG_EXTRACT_OFF_SITE else [warning]  # the router finds that one itself
    page = ExtractedDocument(url=url, content=content, format="markdown", warnings=named)
    router.get_extract_provider("fake")._respond = lambda request, urls: ExtractResponse(
        provider="fake", documents=[page]
    )
    pages = [(await of(router.extract(A))).documents[0] for _ in range(2)]

    assert [page.warnings for page in pages] == [[warning]] * 2
    assert [page.cache.status for page in pages] == ["miss", "miss"]


def test_an_index_named_general_is_the_general_web() -> None:
    general = SearchResponse(provider="brave", query=Q, results=[SearchResult(url=A)])

    assert storable(general, {"index": "general"}) and storable(general, {})
    assert not storable(general, {"index": "news"})


async def test_a_page_as_short_as_a_one_line_reply_is_stored(fake_extract_provider: Any, build: Build) -> None:
    router = build("fake")
    page = ExtractedDocument(url=A, content='{"ok": true}', format="markdown")
    router.get_extract_provider("fake")._respond = lambda request, urls: ExtractResponse(
        provider="fake", documents=[page]
    )
    await of(router.extract(A))
    [hit] = (await of(router.extract(A))).documents

    assert (hit.cache.status, hit.content, hit.warnings) == ("hit", '{"ok": true}', [MSG_EXTRACT_NEAR_EMPTY])
