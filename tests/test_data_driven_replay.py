"""The golden replay checks the search-or-research model and the browse rule, not only the tool table."""

from __future__ import annotations

from typing import Any

import pytest

from scripts import data_driven_router as importer
from web_router.routing.data_driven.browse_rule import browse_rule
from web_router.routing.data_driven.features import featurize
from web_router.routing.data_driven.stage2 import shipped_stage2
from web_router.routing.data_driven.stage2_features import featurize_stage2
from web_router.routing.data_driven.table import shipped_table

PROMPTS = (
    "write a report on EV battery supply chains",
    "what is the capital of France",
    "open https://cpsc.gov/Recalls and find the recall for strollers",
    "extract the table from https://example.com/prices/2024/q3/item-123.html",
)


def _row(prompt: str) -> list[Any]:
    """The golden row web-router's own code gives ``prompt``: what a faithful training run would have written."""
    table, model = shipped_table(), shipped_stage2()
    assert model is not None
    counts = table.row(prompt).counts
    tool = max(counts, key=counts.__getitem__)
    values = featurize_stage2(prompt, model.features)
    if tool == "extract" and browse_rule(prompt):
        final = "browse"
    elif tool in ("search", "research"):
        final = "research" if model.research(prompt) else "search"
    else:
        final = tool
    return [
        prompt,
        featurize(prompt, table.features),
        tool,
        [values[name] for name in model.features],
        model.p_research(prompt),
        final,
    ]


def test_the_replay_accepts_rows_that_match_the_model_and_the_browse_rule() -> None:
    rows = [_row(prompt) for prompt in PROMPTS]
    assert {row[5] for row in rows} >= {"research", "search", "browse", "extract"}
    assert importer.differences(rows) == []


def test_the_replay_flags_a_stage2_feature_value_the_training_code_computed_otherwise() -> None:
    row = _row(PROMPTS[0])
    row[3] = ["changed", *row[3][1:]]
    (line,) = importer.differences([row])
    assert "stage-2 features" in line and "changed" in line


@pytest.mark.parametrize("gap", [1e-6, -1e-3])
def test_the_replay_flags_a_model_score_off_by_more_than_the_bound(gap: float) -> None:
    row = _row(PROMPTS[1])
    row[4] += gap
    (line,) = importer.differences([row])
    assert "p_research" in line


def test_the_replay_accepts_a_score_within_the_bound() -> None:
    row = _row(PROMPTS[1])
    row[4] += importer.P_RESEARCH_BOUND / 2
    assert importer.differences([row]) == []


@pytest.mark.parametrize("prompt", PROMPTS)
def test_the_replay_flags_a_final_method_the_training_code_chose_otherwise(prompt: str) -> None:
    row = _row(prompt)
    row[5] = "search" if row[5] != "search" else "research"
    (line,) = importer.differences([row])
    assert f"-> {row[5]}" in line


def test_rows_that_replay_a_model_need_a_release_that_ships_one() -> None:
    row = _row(PROMPTS[0])
    (line,) = importer.differences([row], table=shipped_table(), stage2=None)
    assert line == importer.MSG_NO_MODEL_SHIPPED
