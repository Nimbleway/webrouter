"""Which text of its results a search shows when they are too long to show whole."""

from __future__ import annotations

from typing import Any

import pytest

from tests.mcp.conftest import data_driven, ok_on
from web_router.constants import MCP_TOOL_FETCH_RAW, MCP_TOOL_SEARCH, MCP_TRUNCATION_MARKER
from web_router.constants_mcp import MCP_TOOL_WEB_RUN
from web_router.constants_search_passages import MCP_MSG_EXCERPTS, PASSAGE_SIZES
from web_router.mcp.search_passages import picked_texts, scored_passages
from web_router.mcp.shaping import shape_search
from web_router.mcp.shaping_fit import render
from web_router.mcp.shaping_search import shape_matching
from web_router.registry import get_provider_class
from web_router.types import SearchResponse, SearchResult

QUESTION = "who won the 2026 election in Freedonia"
FACT = "Rufus Firefly won the 2026 election in Freedonia with 61 percent."
FILLER = "The committee met again to talk over drainage and the summer timetable of the ferry. "
LONG = FILLER * 30
BUDGET = 8000
PASSAGE_CHARS = PASSAGE_SIZES[0]


def _results(*texts: str) -> SearchResponse:
    results = [
        SearchResult(url=f"https://example.com/{n}", title=f"Report {n}", content=text) for n, text in enumerate(texts)
    ]
    return SearchResponse(provider="first", query=QUESTION, results=results, raw={"all ten": len(results)})


def _shaped(response: SearchResponse, request: str = QUESTION, budget: int = BUDGET) -> dict[str, Any]:
    return shape_matching(response, "h_1", request, budget=budget)


def _as_before(response: SearchResponse, budget: int = BUDGET) -> dict[str, Any]:
    return shape_search(response, "h_1", budget=budget)


def _texts(shaped: dict[str, Any]) -> list[str]:
    return [result.get("content", "") for result in shaped["results"]]


def test_a_fact_deep_in_a_result_is_shown_where_its_first_characters_are_not() -> None:
    response = _results(*([LONG] * 6), LONG + FACT + LONG, *([LONG] * 3))
    assert FACT not in render(_as_before(response))
    assert FACT in _texts(_shaped(response))[6]


def test_every_result_keeps_its_address_title_and_place_and_has_text() -> None:
    response = _results(*([LONG] * 9), LONG + FACT)
    shaped = _shaped(response)
    assert [(r["url"], r["title"]) for r in shaped["results"]] == [(r.url, r.title) for r in response.results]
    assert shaped["result_count"] == 10 and shaped["handle"] == "h_1" and all(_texts(shaped))


def test_no_result_loses_its_text_when_there_is_no_room_for_a_passage_of_each() -> None:
    response = _results(*([LONG] * 19), LONG + FACT)
    shaped = _shaped(response)
    assert len(shaped["results"]) == 20 and all(_texts(shaped)) and FACT in _texts(shaped)[-1]


def test_one_line_says_these_are_excerpts_and_no_result_is_marked() -> None:
    sent = render(_shaped(_results(*([LONG + FACT + LONG] * 10))))
    assert sent.count(MCP_MSG_EXCERPTS) == 1 and MCP_TRUNCATION_MARKER.strip() not in sent


@pytest.mark.parametrize("budget", [3_000, 8_000, 24_000])
def test_the_room_is_filled_and_never_passed(budget: int) -> None:
    shaped = _shaped(_results(*([LONG + FACT + LONG] * 10)), budget=budget)
    assert 0.8 * budget < len(render(shaped)) <= budget


def test_text_json_makes_longer_still_fits() -> None:
    shaped = _shaped(_results(*([f'He said "no". \\ "yes" \\ "no"\t"so".\n{FACT}\n' * 60] * 10)))
    assert shaped["note"] == MCP_MSG_EXCERPTS and len(render(shaped)) <= BUDGET


@pytest.mark.parametrize("request_", ["", "of the and", "日本の選挙", "zeppelin"])
def test_a_request_that_matches_nothing_shows_the_first_characters(request_: str) -> None:
    response = _results(*([LONG + FACT] * 10))
    assert _shaped(response, request_) == _as_before(response)


@pytest.mark.parametrize("texts", [[FACT, FILLER], [FACT, ""], [], [""]])
def test_results_that_fit_whole_are_left_as_they_are(texts: list[str]) -> None:
    assert _shaped(_results(*texts)) == _as_before(_results(*texts))


def test_a_written_answer_or_results_that_do_not_all_fit_are_shaped_as_before() -> None:
    long = _results(*([LONG + FACT] * 10))
    answered = long.model_copy(update={"answer": "Rufus Firefly."})
    assert _shaped(answered) == _as_before(answered)
    assert _shaped(long, budget=500) == _as_before(long, budget=500)


@pytest.mark.parametrize(
    ("request_", "fact"),
    [
        ("Freedonia", FACT),
        ("sylvania border", "The Freedonia-Sylvania-border was closed in May."),
        ("כמה קולות קיבל המועמד", "המועמד קיבל 48213 קולות בבחירות."),
        ("من فاز في الانتخابات", "روفوس فاز في الانتخابات العامة."),
    ],
)
def test_one_word_and_other_scripts_find_their_passage(request_: str, fact: str) -> None:
    assert fact in _texts(_shaped(_results(*([LONG] * 4), f"{LONG}\n{fact}\n{LONG}"), request_))[4]


def test_a_line_with_no_sentences_is_cut_between_its_words() -> None:
    line = " ".join(f"word{n}" for n in range(300))
    passages = scored_passages("word7", [("", line)], PASSAGE_CHARS)
    assert " ".join(passage.text for passage in passages) == line
    assert all(len(passage.text) <= PASSAGE_CHARS * 2 for passage in passages)


def test_a_table_keeps_its_rows_as_lines() -> None:
    rows = [f"| District {n} | {n} |" for n in range(200)]
    table = "\n".join([*rows, "| Freedonia North | 48213 |", *rows])
    [text] = _texts(_shaped(_results(LONG + "\n" + table), "Freedonia North votes"))
    assert "| Freedonia North | 48213 |" in text.split("\n")


def _picked(pages: list[tuple[str, str]], room: int) -> list[str]:
    return picked_texts(scored_passages(QUESTION, pages, PASSAGE_CHARS), len(pages), room)


def test_passages_stand_in_reading_order() -> None:
    first, second = (text.ljust(PASSAGE_CHARS - 10, "-") for text in ("Freedonia votes.", FACT))
    filler = "drainage and the ferry".ljust(PASSAGE_CHARS - 10, "-")
    assert _picked([("", "\n".join([filler, first, filler, second]))], 2 * PASSAGE_CHARS) == [f"{first}\n{second}"]


def test_a_passage_that_repeats_a_picked_one_gives_way_to_a_new_one() -> None:
    other = "Chicolini conceded that he lost, not won, the 2026 election in Freedonia."
    assert _picked([("", FACT), ("", FACT), ("", other)], len(FACT) + len(other) + 2) == [FACT, "", other]


@pytest.mark.parametrize(("tool", "asked"), [(MCP_TOOL_WEB_RUN, "prompt"), (MCP_TOOL_SEARCH, "query")])
async def test_both_tools_show_the_matching_passages_and_fetch_raw_keeps_everything(
    monkeypatch: pytest.MonkeyPatch, members: list[str], tool: str, asked: str
) -> None:
    async def search(*_: Any, **__: Any) -> SearchResponse:
        return _results(*([LONG] * 6), LONG + FACT + LONG, *([LONG] * 3))

    monkeypatch.setattr(get_provider_class("first"), "_asearch", search)
    tools = data_driven()
    try:
        answer = await ok_on(tools, tool, **{asked: QUESTION})
        assert FACT in answer["results"][6]["content"] and answer["note"] == MCP_MSG_EXCERPTS
        assert "all ten" in render(await ok_on(tools, MCP_TOOL_FETCH_RAW, handle=answer["handle"]))
    finally:
        await tools.aclose()
