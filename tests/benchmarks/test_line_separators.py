"""A row or a reply holding U+0085, U+2028 or U+2029 is read back whole by every benchmark script.

The scripts write ``rows.jsonl`` with ``ensure_ascii=False``, so these three characters reach the file as they
are, inside a JSON string. ``str.splitlines`` ends a line at each of them; a JSON line and an event stream's
line end at a newline only. Text from a web page can hold one: an answer, a backend's error, a search result.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import httpx
import pytest

from scripts.benchmark_loader import load_script
from tests.benchmarks.conftest import ANSWER_SETUP, EXTRACT_SETUP, answer_scan_row, extract_row, route_row
from tests.benchmarks.conftest import write_frozen_set as _write_set
from web_router.evals import Dataset, Question

AGENT_RUN = Path(__file__).resolve().parents[2] / "benchmarks" / "agent" / "run.py"
AGENT_SIBLINGS = ("direct", "jsonl", "money", "page", "report", "routed", "sections")
"""What the agent benchmark's ``run.py`` imports from its folder, under plain names."""


@pytest.fixture(params=["\u0085", "\u2028", "\u2029"], ids=["U+0085", "U+2028", "U+2029"])
def separator(request: pytest.FixtureRequest) -> str:
    """A character ``str.splitlines`` ends a line at and JSON leaves as it is inside a string."""
    return str(request.param)


@pytest.fixture(scope="module")
def agent_run() -> Iterator[ModuleType]:
    with load_script(AGENT_RUN, "agent_run_under_test", AGENT_SIBLINGS) as module:
        yield module


@pytest.fixture(scope="module")
def agent_report(agent_run: ModuleType) -> ModuleType:
    """The report, as ``run.py`` imported it."""
    return sys.modules["report"]


def _write(folder: Path, setup: dict[str, Any], rows: list[dict[str, Any]]) -> Path:
    """A run folder as the scripts write one: a row a line, every character past ASCII as it is."""
    folder.mkdir(parents=True)
    (folder / "run.json").write_text(json.dumps(setup), encoding="utf-8")
    lines = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    (folder / "rows.jsonl").write_text(lines, encoding="utf-8")
    return folder


def test_the_agent_report_reads_an_answer_holding_a_separator(
    agent_report: ModuleType, tmp_path: Path, separator: str
) -> None:
    rows = [{"question": "q0", "answer": f"one{separator}two"}, {"question": "q1", "answer": "three"}]

    assert agent_report.read(_write(tmp_path / "run", {}, rows))[0] == rows


def test_exclude_counts_a_question_whose_answer_holds_a_separator(
    agent_run: ModuleType, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, separator: str
) -> None:
    full = Dataset(name="frames", questions=[Question(question=f"q{i}", answer="a") for i in range(4)])
    monkeypatch.setattr(
        agent_run.Dataset, "frames", classmethod(lambda cls, path=None, limit=None, seed=0: full.sample(limit, seed))
    )
    asked = [{"question": "q0", "answer": f"one{separator}two"}, {"question": "q1", "answer": "three"}]
    old = _write(tmp_path / "old", {}, asked)

    fresh = agent_run.load_questions(SimpleNamespace(dataset=None, limit=2, seed=1, exclude=[old]))

    assert {q.question for q in fresh.questions} == {"q2", "q3"}


async def test_a_search_result_holding_a_separator_still_reports_the_search_billed(
    agent_run: ModuleType, monkeypatch: pytest.MonkeyPatch, separator: str
) -> None:
    monkeypatch.setenv("KEENABLE_API_KEY", "k")
    result = {"content": [{"type": "text", "text": f"one{separator}two"}], "_meta": {"keenable/usage": {"credits": 1}}}
    called: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        method = json.loads(request.content)["method"]
        called.append(method)
        if method == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {}})
        if method == "tools/call":
            reply = json.dumps({"jsonrpc": "2.0", "id": 2, "result": result}, ensure_ascii=False)
            event = f"event: message\ndata: {reply}\n\n"
            return httpx.Response(200, text=event, headers={"content-type": "text/event-stream"})
        return httpx.Response(202)

    arm = agent_run.build_arm("mcp:keenable", None, 5, agent_run.CLAUDE)
    await agent_run.check_mcp_billing([arm], httpx.MockTransport(handle))

    assert called[-1] == "tools/call", "the reply was read to its usage, so the check let the arm run"


@pytest.mark.parametrize("line_end", ["\r\n", "\r"], ids=["CRLF", "CR"])
async def test_the_billing_check_reads_a_reply_whichever_line_ending_the_stream_uses(
    agent_run: ModuleType, monkeypatch: pytest.MonkeyPatch, line_end: str
) -> None:
    """An event stream ends a line at CRLF, LF or CR; the test above sends LF."""
    monkeypatch.setenv("KEENABLE_API_KEY", "k")
    reply = {"jsonrpc": "2.0", "id": 2, "result": {"content": [], "_meta": {"keenable/usage": {"credits": 1}}}}
    called: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        method = json.loads(request.content)["method"]
        called.append(method)
        if method == "initialize":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {}})
        if method == "tools/call":
            event = f"event: message{line_end}data: {json.dumps(reply)}{line_end}{line_end}"
            return httpx.Response(200, text=event, headers={"content-type": "text/event-stream"})
        return httpx.Response(202)

    arm = agent_run.build_arm("mcp:keenable", None, 5, agent_run.CLAUDE)
    await agent_run.check_mcp_billing([arm], httpx.MockTransport(handle))

    assert called[-1] == "tools/call", "the reply was read to its usage, so the check let the arm run"


def test_extract_scans_combine_when_an_error_holds_a_separator(
    extract_scan: ModuleType, tmp_path: Path, separator: str
) -> None:
    failed = {**extract_row("nimble", "u0", None), "error": f"one{separator}two"}
    first = _write(tmp_path / "a", {**EXTRACT_SETUP, "providers": ["nimble"]}, [failed])
    later = _write(tmp_path / "b", {**EXTRACT_SETUP, "providers": ["exa"]}, [extract_row("exa", "u0", 100)])

    rows, _ = extract_scan.combine([first, later])

    assert rows == [failed, extract_row("exa", "u0", 100)]


def test_a_baseline_scan_is_read_when_an_answer_holds_a_separator(
    answer_scan: ModuleType, tmp_path: Path, separator: str
) -> None:
    search = [
        {"provider": "tavily", "question": f"q{i}", "target": "a", "latency": 0.5, "grade": "correct"} for i in range(2)
    ]
    search[0]["answer"] = f"one{separator}two"
    setup = {"limit": 12, "seed": 0, "max_results": 5, "judge": ANSWER_SETUP["judge"], "providers": ["tavily"]}
    baseline = _write(tmp_path / "search", setup, search)
    rows = [answer_scan_row("perplexity", f"q{i}", "correct") for i in range(2)]

    summary = answer_scan.summarize(rows, {**ANSWER_SETUP, "providers": ["perplexity"], "baseline": str(baseline)})

    tavily = summary["baseline"]["overall"]["tavily"]
    assert (tavily["served"], tavily["correct"]) == (2, 2)


def test_a_scan_to_freeze_is_read_when_an_answer_holds_a_separator(
    frozen_checks: ModuleType, tmp_path: Path, separator: str
) -> None:
    rows = [{"provider": "tavily", "question": "q0", "answer": f"one{separator}two"}]

    assert frozen_checks.read_run(_write(tmp_path / "scan", {}, rows))[1] == rows


def test_a_resumed_run_reads_a_row_holding_a_separator(run_module: ModuleType, tmp_path: Path, separator: str) -> None:
    rows = [{"question_id": "q0", "answer": f"one{separator}two"}, {"question_id": "q1", "answer": "three"}]
    folder = _write(tmp_path / "run", {}, rows)

    assert run_module.written(folder / run_module.ROWS_FILE) == rows


def test_a_joined_question_holding_a_separator_keeps_its_text(
    route_eval: ModuleType, tmp_path: Path, separator: str
) -> None:
    _write_set(tmp_path / "frozen", "tiny", [route_row("nimble", "correct", qid="q0")])
    joined = tmp_path / "joined"
    joined.mkdir()
    question = {"question_id": "q0", "question": f"one{separator}two"}
    (joined / "tiny.jsonl").write_text(json.dumps(question, ensure_ascii=False) + "\n", encoding="utf-8")

    _, questions = route_eval.load_set("tiny", tmp_path / "frozen", joined)

    assert [q.prompt for q in questions] == [question["question"]]
