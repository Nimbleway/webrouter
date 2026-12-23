"""The command line with a cache: ``WEB_ROUTER_CACHE`` turns it on, ``--max-age`` and ``--no-cache`` steer it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from web_router.cli import run
from web_router.constants_cli import EXIT_CONFIG, EXIT_OK, EXIT_USAGE


def _run(capsys: pytest.CaptureFixture[str], *argv: str) -> tuple[int, Any]:
    status = run(list(argv))
    out, _ = capsys.readouterr()
    return status, json.loads(out) if out else None


@pytest.fixture
def cache_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "cache.db"
    monkeypatch.setenv("WEB_ROUTER_CACHE", str(path))
    return path


def test_a_repeat_command_is_served_from_the_cache_the_environment_names(
    fake_provider: Any, cache_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _, first = _run(capsys, "search", "hello", "-p", "fake")
    status, second = _run(capsys, "search", "hello", "-p", "fake", "--max-age", "3600")

    assert status == EXIT_OK and cache_file.exists()
    assert first["cache"]["status"] == "miss"
    assert second["cache"]["status"] == "hit" and second["cost_source"] == "cached"


@pytest.mark.parametrize("command", [("search", "hello"), ("extract", "https://example.com/a"), ("answer", "who")])
def test_no_cache_leaves_the_cache_unused(
    fake_provider: Any,
    fake_extract_provider: Any,
    fake_answer_provider: Any,
    cache_file: Path,
    capsys: pytest.CaptureFixture[str],
    command: tuple[str, str],
) -> None:
    status, out = _run(capsys, *command, "-p", "fake", "--no-cache", "--max-age", "60")

    assert status == EXIT_OK and not cache_file.exists()
    assert out.get("cache") is None and all(page.get("cache") is None for page in out.get("documents", []))


def test_a_max_age_changes_nothing_without_a_cache(
    fake_provider: Any, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("WEB_ROUTER_CACHE", raising=False)
    status, out = _run(capsys, "search", "hello", "-p", "fake", "--max-age", "60")

    assert status == EXIT_OK and out["results"] and out.get("cache") is None


@pytest.mark.parametrize("value", ["-1", "inf", "nan", "soon"])
def test_a_max_age_that_is_not_seconds_is_refused_before_the_cache_opens(
    value: str, cache_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, out = _run(capsys, "search", "hello", "--max-age", value)

    assert (status, out) == (EXIT_USAGE, None) and not cache_file.exists()


@pytest.mark.parametrize("command", [("search", "hello"), ("extract", "https://example.com/a"), ("answer", "who")])
def test_every_cached_command_passes_its_max_age_on(
    fake_provider: Any,
    fake_extract_provider: Any,
    fake_answer_provider: Any,
    cache_file: Path,
    capsys: pytest.CaptureFixture[str],
    command: tuple[str, str],
) -> None:
    _run(capsys, *command, "-p", "fake")
    _, fresh = _run(capsys, *command, "-p", "fake", "--max-age", "0")

    block = fresh["documents"][0]["cache"] if "documents" in fresh else fresh["cache"]
    assert (block["status"], block["reason"]) == ("miss", "max_age_0")


def test_a_cache_that_cannot_open_is_the_error_envelope(
    fake_provider: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WEB_ROUTER_CACHE", str(tmp_path))  # a directory, not a file

    status = run(["search", "hello", "-p", "fake"])
    out, err = capsys.readouterr()

    assert (status, out) == (EXIT_CONFIG, "")
    assert json.loads(err)["error"]["message"]


def test_a_command_the_cache_never_serves_does_not_open_it(
    cache_file: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    status, _ = _run(capsys, "providers")

    assert status == EXIT_OK and not cache_file.exists()
