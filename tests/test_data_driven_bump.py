"""The scheduled bump's script: it reads the locked ``webrouter-data-driven`` and its range, and adds a fragment."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from scripts import changelog
from scripts import data_driven_bump as bump

PYPROJECT = 'dependencies = [\n    "httpx>=0.27",\n    "webrouter-data-driven>=0.2.0,<1",\n]\n'
LOCK = (
    '[[package]]\nname = "httpx"\nversion = "0.28.1"\n\n[[package]]\nname = "webrouter-data-driven"\nversion = "{}"\n'
)
WITHIN = bump.Range("0.2.0", "1")


@pytest.mark.parametrize(
    "text", ["dependencies = []\n", PYPROJECT + PYPROJECT, PYPROJECT.replace(">=0.2.0,<1", "==0.2.0")]
)
def test_no_range_two_ranges_or_an_exact_pin_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="expected one"):
        bump.allowed(text)


def test_the_range_is_read_from_pyproject() -> None:
    assert bump.allowed(PYPROJECT) == WITHIN


@pytest.mark.parametrize("text", ['[[package]]\nname = "httpx"\nversion = "0.28.1"\n', LOCK.format("0.2.0") * 2])
def test_no_or_two_locked_packages_are_refused(text: str) -> None:
    with pytest.raises(ValueError, match="expected one"):
        bump.locked(text)


def test_the_locked_version_is_read_from_uv_lock() -> None:
    assert bump.locked(LOCK.format("0.2.1")) == "0.2.1"


@pytest.mark.parametrize(
    ("latest", "current", "expected"),
    [("0.3.0", "0.2.0", True), ("0.10.0", "0.9.1", True), ("0.2.0", "0.2.0", False), ("0.1.9", "0.2.0", False)],
)
def test_newer_compares_releases_by_number(latest: str, current: str, expected: bool) -> None:
    assert bump.newer(latest, current, bump.Range("0.1.0", "1")) is expected


@pytest.mark.parametrize("latest", ["1.0.0", "2.1.0"])
def test_a_release_above_the_range_is_never_taken(latest: str) -> None:
    assert not bump.newer(latest, "0.2.0", WITHIN)


@pytest.mark.parametrize("latest", ["0.3.0rc1", "0.3.0.dev1", ""])
def test_a_pre_release_or_odd_version_is_never_newer(latest: str) -> None:
    assert not bump.newer(latest, "0.2.0", WITHIN)


def test_bump_adds_a_valid_fragment_and_leaves_pyproject_alone(tmp_path: Path) -> None:
    (tmp_path / "changelog.d").mkdir()
    bump.bump("0.3.0", "0.2.0", root=tmp_path)
    (fragment,) = (tmp_path / "changelog.d").iterdir()
    assert fragment.name == "data-driven-router-0-3-0.changed.md"
    assert changelog.NAME.match(fragment.name)
    text = fragment.read_text(encoding="utf-8")
    assert "0.3.0" in text and "0.2.0" in text and len(text) <= changelog.MAX_CHARS


def test_main_changes_nothing_when_pypi_has_nothing_newer(monkeypatch: pytest.MonkeyPatch) -> None:
    current = bump.locked(bump.LOCK.read_text(encoding="utf-8"))
    monkeypatch.setattr(bump, "latest_on_pypi", lambda: current)
    monkeypatch.setattr(bump, "bump", lambda *_, **__: pytest.fail("bumped with nothing newer"))
    assert bump.main([]) == 0


def test_main_writes_the_new_and_old_version_for_the_workflow(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    current = bump.locked(bump.LOCK.read_text(encoding="utf-8"))
    output, bumped = tmp_path / "output", []
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(bump, "latest_on_pypi", lambda: "0.99.0")
    monkeypatch.setattr(bump, "bump", lambda version, was: bumped.append((version, was)))
    assert bump.main([]) == 0
    assert bumped == [("0.99.0", current)]
    assert capsys.readouterr().out == "0.99.0\n"
    assert output.read_text(encoding="utf-8") == f"version=0.99.0\nwas={current}\n"


def test_check_runs_as_its_own_process_and_changes_nothing() -> None:
    before = bump.PYPROJECT.read_text(encoding="utf-8"), bump.LOCK.read_text(encoding="utf-8")
    run = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from scripts import data_driven_bump as b; "
            "b.latest_on_pypi = lambda: '0.2.0'; sys.exit(b.main(['--check']))",
        ],
        cwd=bump.ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    assert run.stdout.startswith("locked ") and "allowed >=0.2.0,<1" in run.stdout
    assert (bump.PYPROJECT.read_text(encoding="utf-8"), bump.LOCK.read_text(encoding="utf-8")) == before
