"""The sources of a Perplexity run whose searches ran inside programs, as ``high`` effort does.

Verified against the live API on 2026-12-24, with ``effort: "high"`` answered as
``high@2026-12-10.0``: two calls returned no ``search_results`` and no
``fetch_url_results`` item. Every page was in a ``program_output`` item, whose
``result`` is JSON holding what the program printed, itself the JSON the search
or fetch returned. Those pages carry no ``id``, so nothing in the response ties
the answer's ``[web:0]`` to one of them.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from tests.providers._answer_stub import stub_answer_api
from tests.providers._perplexity_answer_payload import answered
from tests.providers._perplexity_program_payload import FETCHED, PROGRAM_TEXT, SEARCHED, program_output, program_run
from tests.providers._perplexity_research_stub import FINISHED_OUTPUT, QUESTION, run, stub
from web_router.providers.perplexity import PerplexityAnswerProvider, PerplexityResearchProvider
from web_router.types import Citation, ResearchRequest
from web_router.types_answer import AnswerRequest

CHRONOLOGY = "https://sqlite.org/chronology.html"
NEWS = "https://sqlite.org/news.html"
RELEASE = "https://www.sqlite.org/releaselog/3_55_0.html"


@pytest.fixture(autouse=True)
def key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PERPLEXITY_API_KEY", "test-key")


def researched(output: list[dict[str, Any]]) -> list[Citation]:
    provider = PerplexityResearchProvider()
    stub(provider, started=run("completed", output=output, incomplete_details=None))
    return provider.research(ResearchRequest(query=QUESTION, effort="high")).citations


def test_research_cites_the_pages_its_programs_printed() -> None:
    searched, fetched = program_output(json.dumps(SEARCHED)), program_output(json.dumps(FETCHED))

    citations = researched(program_run(searched, fetched))

    assert [citation.url for citation in citations] == [CHRONOLOGY, NEWS, RELEASE], "a page read twice is cited once"
    assert citations[0].title == "History Of SQLite Releases"
    assert citations[0].snippet == "History Of SQLite Releases |2026-12-07|3.55.0|"
    assert citations[0].extra == {"date": "2026-03-20", "domain": "sqlite.org", "last_updated": "2026-12-08"}
    assert citations[2].snippet == "|Version|Release date| |SQLite 3.55.0|2026-12-07|", "a fetched page's text"
    assert "content" not in citations[2].extra


def test_an_answer_cites_them_and_ties_none_to_its_markers() -> None:
    provider = PerplexityAnswerProvider()
    output = program_run(program_output(json.dumps(SEARCHED)))
    stub_answer_api(provider, {**answered(), "output": output})

    response = provider.answer(AnswerRequest(query=QUESTION))

    assert response.answer == PROGRAM_TEXT
    assert [(citation.url, citation.field) for citation in response.citations] == [(CHRONOLOGY, None), (NEWS, None)]


def test_pages_are_found_wherever_the_program_put_them() -> None:
    nested = program_output("Searching", json.dumps({"sqlite": {"results": SEARCHED}}), json.dumps([FETCHED]))

    assert [citation.url for citation in researched(program_run(nested))] == [CHRONOLOGY, NEWS, RELEASE]


def test_a_listed_source_comes_before_a_printed_one() -> None:
    printed = program_output(json.dumps([*SEARCHED, {"url": "https://en.wikipedia.org/wiki/Eiffel_Tower"}]))

    urls = [citation.url for citation in researched([printed, *FINISHED_OUTPUT])]

    assert urls == ["https://en.wikipedia.org/wiki/Eiffel_Tower", CHRONOLOGY, NEWS]


@pytest.mark.parametrize(
    "odd",
    [
        {"title": "A", "snippet": ["p1", "p2"]},
        {"title": "A", "content": {"text": "p"}},
        {"title": 2026, "snippet": "s"},
    ],
)
def test_a_title_or_text_that_is_not_plain_text_does_not_fail_the_call(odd: dict[str, Any]) -> None:
    printed = program_output(json.dumps([{"url": "https://example.com/odd", **odd}, *SEARCHED]))

    citations = researched(program_run(printed))

    assert [citation.url for citation in citations] == ["https://example.com/odd", CHRONOLOGY, NEWS]


def test_text_nested_too_deep_to_parse_does_not_fail_the_call() -> None:
    depth = 200_000
    printed = program_output("[" * depth + "]" * depth, json.dumps(SEARCHED))

    assert [citation.url for citation in researched(program_run(printed))] == [CHRONOLOGY, NEWS]


def test_an_address_with_no_title_and_no_text_is_not_a_source_but_the_pages_in_it_are() -> None:
    printed = program_output(
        json.dumps({"url": "https://example.com/index", "results": SEARCHED}),
        json.dumps([{"url": "https://example.com/dead", "error": "timeout", "content": None}]),
    )

    assert [citation.url for citation in researched(program_run(printed))] == [CHRONOLOGY, NEWS]


@pytest.mark.parametrize(
    "result",
    [
        "[]",
        '{"format": "code_mode/v1"}',
        '{"output": [null, {"type": "text"}, {"type": "text", "text": null}]}',
        json.dumps({"output": [{"type": "text", "text": '[{"url": null}, {"url": ""}, {"url": "/download"}, 3]'}]}),
    ],
)
def test_a_program_that_printed_no_page_adds_no_source(result: str) -> None:
    assert researched(program_run({"type": "program_output", "status": "incomplete", "result": result})) == []
