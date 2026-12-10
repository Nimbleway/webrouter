"""What a model or table builder outside web-router imports to split text and name modes exactly as routing does."""

from __future__ import annotations

from typing import Any

import pytest

from scripts import data_driven_providers
from web_router.constants_data_driven import DATA_DRIVEN_MANIFEST_FILE
from web_router.registry import available_providers, get_provider_class
from web_router.routing.data_driven.modes import MEASURED_DEPTH, measured_mode
from web_router.routing.data_driven.stage2 import shipped_stage2, words_and_pairs
from web_router.routing.data_driven.table import read_release

P_RESEARCH_BEFORE_THE_SPLITTER_WAS_EXPORTED = {
    "What is the capital of France?": 0.027309780290772752,
    "Compare the pricing of the top 5 CRM tools for small teams in 2025, with sources": 0.993163032555083,
    "latest news on OpenAI": 0.10363273962321606,
    "Write a detailed report on lithium supply chains and the risks to EV makers": 0.9018446803183251,
    "python requests timeout example": 0.1049400709087397,
    "Who won the 2022 World Cup? who won": 0.015908509489727076,
}

MEASURED_MODE_BEFORE_IT_MOVED_INTO_THE_PACKAGE = {
    "brave.search@base": (True, None),
    "exa.search@low": (True, "exa-lite+fast"),
    "exa.search@high": (True, "exa-deep-lite+fast"),
    "keenable.search@low": (True, "keenable-realtime+fast"),
    "keenable.search@high": (True, "keenable-pro+fast"),
    "nimble.search@base": (True, "fast"),
    "parallel.search@low": (True, "parallel-turbo+fast"),
    "parallel.search@high": (True, "parallel-advanced+fast"),
    "tavily.search@base": (True, "fast"),
    "you.search@base": (True, "fast"),
    "linkup.search@low": (True, "linkup-flash+fast"),
    "linkup.search@high": (True, "linkup-standard+fast"),
    "perplexity.search@low": (True, "perplexity-fast+fast"),
    "perplexity.search@high": (True, "fast"),
    "firecrawl.search@base": (True, None),
}


def test_words_and_pairs_are_the_lowercased_words_then_each_adjacent_pair_in_order() -> None:
    assert words_and_pairs("Who won the World Cup? Who won") == [
        "who",
        "won",
        "the",
        "world",
        "cup",
        "who",
        "won",
        "who won",
        "won the",
        "the world",
        "world cup",
        "cup who",
        "who won",
    ]


def test_words_and_pairs_of_text_with_no_words_is_empty() -> None:
    assert words_and_pairs(" ?! ") == []


@pytest.mark.parametrize(("text", "before"), P_RESEARCH_BEFORE_THE_SPLITTER_WAS_EXPORTED.items())
def test_the_search_or_research_score_is_unchanged_by_exporting_the_splitter(text: str, before: float) -> None:
    model = shipped_stage2()
    assert model is not None
    assert model.p_research(text) == pytest.approx(before, abs=1e-12)


def _shipped_search_rows() -> list[dict[str, Any]]:
    named = read_release(DATA_DRIVEN_MANIFEST_FILE)["method_table"]
    rows = read_release(named["file"], sha256=named["sha256"])["rows"]
    return [row for row in rows if row["method"] == "search" and row["provider"] in available_providers()]


def test_every_shipped_search_row_that_web_router_can_run_is_covered() -> None:
    assert sorted(row["arm"] for row in _shipped_search_rows()) == sorted(
        MEASURED_MODE_BEFORE_IT_MOVED_INTO_THE_PACKAGE
    )


@pytest.mark.parametrize("row", _shipped_search_rows(), ids=lambda row: row["arm"])
def test_measured_mode_names_the_same_mode_from_the_package_as_it_did_from_the_script(row: dict[str, Any]) -> None:
    tier = row["arm"].rsplit("@", 1)[1]
    effort = None if tier == data_driven_providers.SINGLE_TIER else tier
    provider = get_provider_class(row["provider"])(api_key="unused")
    assert measured_mode(provider, effort, MEASURED_DEPTH) == MEASURED_MODE_BEFORE_IT_MOVED_INTO_THE_PACKAGE[row["arm"]]


def test_the_importer_derives_modes_with_the_packages_measured_mode() -> None:
    assert data_driven_providers.measured_mode is measured_mode
