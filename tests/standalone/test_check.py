"""The driver's own pieces: reading a CLI's JSON past stray lines, and the baseline it writes."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tests.standalone.check import judge, last_json, write_baseline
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
    assert '\n    "WebRouter": ["method:search", "method:search.query"]\n' in path.read_text()
    assert json.loads(path.read_text())["api"] == observed["api"]
    assert judge(observed, False, path) == ([], [])


def test_a_run_that_breaks_a_rule_never_rewrites_the_baseline(tmp_path: Path) -> None:
    path = tmp_path / "baseline.json"
    write_baseline(_observed(), path)
    observed = _observed()
    observed["network"] = ["1 lookup 'example.com'"]
    observed["api"].clear()

    failures, _ = judge(observed, True, path)
    assert "public API: WebRouter removed" in failures
    assert json.loads(path.read_text())["api"] == {"WebRouter": ["method:search", "method:search.query"]}
