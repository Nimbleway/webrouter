"""The driver's own pieces: reading a CLI's JSON past stray lines, and the baseline it writes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.standalone.check import REFRESH_HINT, judge, last_json, write_baseline
from tests.standalone.compare import project
from tests.standalone.test_compare import _observed


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"error": {"type": "X"}}\n', {"error": {"type": "X"}}),
        ('DeprecationWarning: soon\n{"keyless": {}}\n\n', {"keyless": {}}),
        ("Traceback (most recent call last):\n  boom\n", {}),
        ("[1, 2]\n", {}),
        ("", {}),
    ],
)
def test_last_json_reads_the_final_object_and_nothing_else(text: str, expected: dict[str, object]) -> None:
    assert last_json(text) == expected


def test_the_written_baseline_reads_back_and_passes_the_same_run(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    observed = _observed()

    assert judge(observed, True, path) == ([], ["baseline.json rewritten"])
    assert json.loads(path.read_text()) == project(observed)
    assert judge(observed, False, path) == ([], [])


def test_a_run_that_breaks_a_rule_never_rewrites_the_baseline(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    write_baseline(_observed(), path)
    observed = _observed()
    written = path.read_text()
    observed["network"] = ["1 lookup 'example.com'"]
    observed["wheel"]["entry_points"].clear()

    failures, _ = judge(observed, True, path)
    assert "entry point: webrouter removed" in failures
    assert path.read_text() == written


def test_a_baseline_failure_says_how_to_refresh_it(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    write_baseline(_observed(), path)
    observed = _observed()
    observed["mcp"]["mcp"]["tools"].clear()

    failures, notes = judge(observed, False, path)
    assert failures == ["MCP tool: search removed"]
    assert notes == [REFRESH_HINT]
