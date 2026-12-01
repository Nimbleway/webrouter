"""The agent benchmark report's answer-length section: how long each arm's final answer ran."""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

AGENT_BENCH = Path(__file__).resolve().parents[2] / "benchmarks" / "agent"
SETUP: dict[str, Any] = {
    "limit": 3,
    "seed": 0,
    "repeats": 1,
    "model": "claude-opus-5",
    "surface": "Claude Managed Agents",
    "max_results": 5,
    "timeout": 600.0,
    "session_budget_usd": 2.0,
    "judge": "openai:gpt-4o",
    "started": "2026-09-29T00:00:00+00:00",
}
NATIVE, ROUTER = "claude-native", "web-router:nimble"


@pytest.fixture(scope="module")
def report() -> Iterator[ModuleType]:
    sys.path.insert(0, str(AGENT_BENCH))
    try:
        import report

        yield report
    finally:
        sys.path.remove(str(AGENT_BENCH))
        for name in ("report", "page", "sections"):
            sys.modules.pop(name, None)


def _row(arm: str, index: int, answer: str | None, error: str | None = None) -> dict[str, Any]:
    return {
        "arm": arm,
        "repeat": 0,
        "index": index,
        "question": f"q{index}",
        "gold": "a",
        "reasoning_types": "Numerical reasoning",
        "answer": answer,
        "grade": None if error else "correct",
        "error": error,
        "failed_at": "agent" if error else None,
        "latency": 1.0,
        "model_calls": 1,
        "tool_calls": 1,
        "tool_errors": 0,
        "tool_chars": 10,
        "input_tokens": 100,
        "output_tokens": 10,
        "web_searches": 0,
        "list_cost_usd": None,
        "providers": [],
    }


def _build(report: ModuleType, rows: list[dict[str, Any]]) -> tuple[dict[str, Any], str]:
    return report.build(rows, {**SETUP, "arms": list(dict.fromkeys(r["arm"] for r in rows))})


def test_answer_length_is_counted_per_arm_and_set_beside_the_baseline(report: ModuleType) -> None:
    native = [_row(NATIVE, i, "x" * n) for i, n in enumerate((100, 200, 600))]
    router = [_row(ROUTER, i, "x" * n) for i, n in enumerate((40, 50, 60))]

    summary, markdown = _build(report, native + router)

    arms = summary["arms"]
    assert (arms[NATIVE]["answer_chars_p50"], arms[NATIVE]["answer_chars_p95"]) == (200, 600)
    assert (arms[ROUTER]["answer_chars_p50"], arms[ROUTER]["answer_chars_p95"]) == (50, 60)
    assert f"| `{NATIVE}` | 200 | 600 | — |" in markdown, "the baseline is not compared with itself"
    assert f"| `{ROUTER}` | 50 | 60 | 0.25x |" in markdown


def test_each_platform_s_arms_are_set_beside_their_own_baseline(report: ModuleType) -> None:
    lengths = {NATIVE: 100, "claude/" + ROUTER: 50, "openai-native": 20, "openai/" + ROUTER: 30}
    rows = [_row(arm, 0, "x" * n) for arm, n in lengths.items()]
    platform_setup = {"claude": {"model": "claude-opus-5"}, "openai": {"model": "gpt-5", "max_turns": 30}}
    setup = {**SETUP, "platforms": ["claude", "openai"], "platform_setup": platform_setup, "arms": list(lengths)}

    _, markdown = report.build(rows, setup)

    assert f"| `claude/{ROUTER}` | 50 | 50 | 0.50x |" in markdown
    assert f"| `openai/{ROUTER}` | 30 | 30 | 1.50x |" in markdown, "against OpenAI's native, not Claude's"


def test_a_failed_run_has_no_answer_to_measure(report: ModuleType) -> None:
    rows = [
        _row(NATIVE, 0, "x" * 10),
        _row(NATIVE, 1, None, error="timed out"),
        _row(NATIVE, 2, ""),  # a placeholder row of a run still going: served, with nothing answered
        _row(ROUTER, 0, None, error="boom"),
    ]

    summary, markdown = _build(report, rows)

    assert summary["arms"][NATIVE]["answer_chars_p50"] == 10, "the failed run is left out, not counted as empty"
    assert summary["arms"][ROUTER]["answer_chars_p50"] is None
    assert f"| `{ROUTER}` | n/a | n/a | — |" in markdown
