"""The agent benchmark's estimated all-in cost: the model's bill and each backend's, priced from a run's rows."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import pytest

AGENT_BENCH = Path(__file__).resolve().parents[2] / "benchmarks" / "agent"
SETUP: dict[str, Any] = {
    "limit": 2,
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
RATES = {"input": 1.0, "cached_input": 0.1, "output": 10.0, "web_search": 10.0}
LIST_PRICES = {("fast", "search"): 0.005, ("fast", "extract"): 0.001}
NATIVE, ROUTER = "claude-native", "web-router:fast"


@pytest.fixture
def allin(monkeypatch: pytest.MonkeyPatch) -> Iterator[ModuleType]:
    sys.path.insert(0, str(AGENT_BENCH))
    try:
        import allin

        row = SimpleNamespace(source_url="https://example.com/pricing", checked=None)
        monkeypatch.setattr(allin.prices, "estimate", lambda vendor, method: LIST_PRICES.get((vendor, method)))
        monkeypatch.setattr(allin.prices, "price", lambda vendor, method: row if vendor == "fast" else None)
        yield allin
    finally:
        sys.path.remove(str(AGENT_BENCH))
        for name in ("allin", "allin_page", "report", "page", "sections"):
            sys.modules.pop(name, None)


def _row(arm: str, index: int, grade: str = "correct", **extra: Any) -> dict[str, Any]:
    return {
        "arm": arm,
        "platform": "claude",
        "repeat": 0,
        "index": index,
        "question": f"q{index}",
        "gold": "a",
        "reasoning_types": "Numerical reasoning",
        "answer": "a",
        "grade": grade,
        "error": None,
        "failed_at": None,
        "latency": 1.0,
        "model_calls": 1,
        "tool_calls": 1,
        "tool_errors": 0,
        "tool_chars": 10,
        "input_tokens": 1_000_000,
        "cached_input_tokens": 0,
        "output_tokens": 100_000,
        "web_searches": 0,
        "list_cost_usd": 0.10,
        "providers": [],
        "calls": [],
        **extra,
    }


def _build(allin: ModuleType, rows: list[dict[str, Any]], rates: dict[str, float] | None = None) -> dict[str, Any]:
    setup = {**SETUP, "platform": rows[0]["platform"], "arms": list(dict.fromkeys(r["arm"] for r in rows))}
    return allin.build(rows, setup, rates)


def test_a_claude_arm_is_what_anthropic_reported_plus_each_backend_call_at_list_price(allin: ModuleType) -> None:
    rows = [
        _row(NATIVE, 0),
        _row(NATIVE, 1, "incorrect"),
        _row(ROUTER, 0, calls=["fast:search", "fast:search", "fast:read"]),
        _row(ROUTER, 1, grade=None, error="timed out", calls=["fast:search"]),
    ]

    result = _build(allin, rows)

    router = result["arms"][ROUTER]
    assert router["model_cost_usd"] == pytest.approx(0.20) and router["model_cost_source"] == allin.REPORTED
    assert router["backend_cost_usd"] == pytest.approx(0.016)
    assert router["allin_total_usd"] == pytest.approx(0.216), "the failed run's bill is in the total"
    assert router["allin_per_correct_usd"] == pytest.approx(0.216), "over the one run graded correct"
    assert result["arms"][NATIVE]["allin_per_correct_usd"] == pytest.approx(0.20)
    assert (router["allin_mean_usd"], router["allin_median_usd"]) == pytest.approx((0.108, 0.108))
    assert "| 1.08x |" in allin.markdown(result)
    assert result["prices"]["fast:read"]["usd_per_call"] == LIST_PRICES["fast", "extract"]


def test_an_openai_arm_is_priced_only_at_the_rates_given(allin: ModuleType) -> None:
    row = _row("openai-native", 0, platform="openai", list_cost_usd=None, cached_input_tokens=500_000, web_searches=2)

    assert _build(allin, [row])["arms"]["openai-native"]["allin_total_usd"] is None, "no rate is built in"
    priced = _build(allin, [row], RATES)["arms"]["openai-native"]

    # 0.5M fresh input + 0.5M cached + 0.1M output, and two built-in searches.
    assert priced["allin_total_usd"] == pytest.approx(0.5 + 0.05 + 1.0 + 0.02)
    assert priced["model_cost_source"] == allin.ESTIMATED
    silent = _build(allin, [row, {**row, "index": 1, "input_tokens": 0}], RATES)["arms"]["openai-native"]
    assert silent["unpriced"] == {"model cost not reported": 1}, "an answered run with no token count is not free"
    failed = {**row, "index": 1, "input_tokens": 0, "output_tokens": 0, "web_searches": 0, "error": "424"}
    assert not _build(allin, [row, failed], RATES)["arms"]["openai-native"]["lower_bound"], "it reported no usage"


@pytest.mark.parametrize(
    ("extra", "left_out"),
    [
        ({"calls": ["fast:search", "quiet:search"]}, "quiet:search"),
        ({"calls": ["fast:browse"]}, "fast:browse"),
        ({"calls": None, "providers": ["fast"]}, "calls not recorded"),
        ({"calls": None, "searches": 1}, "calls not recorded"),
        ({"calls": None, "extract_urls": 1}, "calls not recorded"),
    ],
)
def test_a_call_with_no_price_makes_the_arm_a_lower_bound(
    allin: ModuleType, extra: dict[str, Any], left_out: str
) -> None:
    result = _build(allin, [_row(NATIVE, 0), _row(ROUTER, 0, **extra), _row(ROUTER, 1)])

    router = result["arms"][ROUTER]
    assert router["lower_bound"] and router["unpriced"] == {left_out: 1} and router["unpriced_runs"] == 1
    text = allin.markdown(result)
    assert f"- `{ROUTER}`: {left_out} (1) in 1 runs" in text
    assert "| ≥ $" in text and "x |" not in text, "a bound is marked, and no ratio is read from it"


@pytest.mark.parametrize("known_cost", [0.0, 0.10])
def test_a_run_whose_model_cost_nobody_stated_makes_the_arm_a_lower_bound(allin: ModuleType, known_cost: float) -> None:
    rows = [_row(NATIVE, 0, list_cost_usd=known_cost), _row(NATIVE, 1, list_cost_usd=None)]

    result = _build(allin, rows)
    arm = result["arms"][NATIVE]

    assert arm["allin_total_usd"] == pytest.approx(known_cost) and arm["lower_bound"]
    assert arm["unpriced"] == {"model cost not reported": 1}
    assert f"| `{NATIVE}` | 2 / 2 | ≥ ${known_cost:.2f} | $0.00 | ≥ ${known_cost:.2f} |" in allin.markdown(result)
    none_known = _build(allin, [_row(NATIVE, 0, list_cost_usd=None)])["arms"][NATIVE]
    assert "| n/a | $0.00 | n/a |" in allin.markdown(_build(allin, [_row(NATIVE, 0, list_cost_usd=None)]))
    assert none_known["allin_total_usd"] is None, "with no run's cost known there is no total to bound"


def test_each_platform_is_set_beside_its_own_baseline_and_nothing_is_divided_by_no_correct_answer(
    allin: ModuleType,
) -> None:
    openai = {"platform": "openai", "list_cost_usd": None}
    rows = [
        _row(NATIVE, 0, list_cost_usd=0.40),
        _row("claude/" + ROUTER, 0, "incorrect"),
        _row("openai-native", 0, **openai),
        _row("openai/" + ROUTER, 0, **openai, output_tokens=0, calls=["fast:search"]),
    ]
    platform_setup = {"claude": {"model": "claude-opus-5"}, "openai": {"model": "gpt-5", "max_turns": 30}}
    setup = {**SETUP, "platforms": ["claude", "openai"], "platform_setup": platform_setup}

    result = allin.build(rows, {**setup, "arms": [r["arm"] for r in rows]}, RATES)
    text = allin.markdown(result)

    assert result["arms"]["claude/" + ROUTER]["allin_per_correct_usd"] is None
    assert f"| `claude/{ROUTER}` | 0 / 1 | $0.10 | $0.00 | $0.10 | $0.1000 | n/a | — |" in text
    # OpenAI's native is $2.00 a run at these rates and its web-router arm $1.005: 0.50x, not 2.5x of Claude's $0.40.
    assert f"| `openai/{ROUTER}` | 1 / 1 | $1.00 | $0.01 | $1.00 | $1.0050 | $1.0050 | 0.50x |" in text
    unpriced = allin.markdown(allin.build(rows, {**setup, "arms": [r["arm"] for r in rows]}, None))
    assert "| `openai-native` | 1 / 1 | n/a | $0.00 | n/a | n/a | n/a | — |" in unpriced
    assert "No `--openai-rates` were given" in unpriced


def test_a_row_from_before_cached_input_was_counted_is_not_priced_at_the_full_rate(allin: ModuleType) -> None:
    row = _row("openai-native", 0, platform="openai", list_cost_usd=None)
    del row["cached_input_tokens"]

    arm = _build(allin, [row], RATES)["arms"]["openai-native"]

    assert arm["allin_total_usd"] is None and arm["unpriced"] == {"model cost not reported": 1}


def test_rates_need_every_key(allin: ModuleType) -> None:
    assert allin.parse_rates("input=1,cached_input=0.1,output=10,web_search=10") == RATES
    rest = "cached_input=0.1,output=10,web_search=10"
    for bad in ("input=1,output=10", f"input=-1,{rest}", f"input=nan,{rest}", f"input=1,input=2,{rest}", "nonsense"):
        with pytest.raises(argparse.ArgumentTypeError):
            allin.parse_rates(bad)


def test_the_command_writes_beside_the_run_or_where_told(allin: ModuleType, tmp_path: Path) -> None:
    run, out = tmp_path / "run", tmp_path / "out"
    run.mkdir()
    (run / "rows.jsonl").write_text(json.dumps(_row(NATIVE, 0)) + "\n", encoding="utf-8")
    (run / "run.json").write_text(json.dumps({**SETUP, "arms": [NATIVE]}), encoding="utf-8")

    allin.main([str(run), "--out", str(out)])

    assert json.loads((out / "allin.json").read_text(encoding="utf-8"))["estimate"] is True
    assert (out / "allin.md").read_text(encoding="utf-8").startswith("# Estimated all-in cost")
    assert not (run / "allin.json").exists()
    allin.main([str(run)])
    assert (run / "allin.json").exists() and (run / "allin.md").exists(), "beside the run by default"
