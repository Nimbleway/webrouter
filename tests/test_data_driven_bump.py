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


def releases(*versions: str, yanked: tuple[str, ...] = ()) -> dict[str, list[dict[str, bool]]]:
    return {version: [{"yanked": version in yanked}] for version in versions}


@pytest.mark.parametrize(
    "text", ["dependencies = []\n", PYPROJECT + PYPROJECT, PYPROJECT.replace(">=0.2.0,<1", "==0.2.0")]
)
def test_no_range_two_ranges_or_an_exact_pin_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="expected one"):
        bump.ceiling(text)


def test_the_upper_bound_is_read_from_pyproject() -> None:
    assert bump.ceiling(PYPROJECT) == "1"


@pytest.mark.parametrize("text", ['[[package]]\nname = "httpx"\nversion = "0.28.1"\n', LOCK.format("0.2.0") * 2])
def test_no_or_two_locked_packages_are_refused(text: str) -> None:
    with pytest.raises(ValueError, match="expected one"):
        bump.locked(text)


def test_the_locked_version_is_read_from_uv_lock() -> None:
    assert bump.locked(LOCK.format("0.2.1")) == "0.2.1"


@pytest.mark.parametrize(
    ("published", "current", "expected"),
    [
        (("0.2.0", "0.3.0"), "0.2.0", "0.3.0"),
        (("0.9.1", "0.10.0", "0.9.2"), "0.9.1", "0.10.0"),
        (("0.2.0",), "0.2.0", None),
        (("0.1.9", "0.2.0"), "0.2.0", None),
    ],
)
def test_newest_compares_releases_by_number(published: tuple[str, ...], current: str, expected: str | None) -> None:
    assert bump.newest(releases(*published), current, "1") == expected


def test_a_release_at_or_above_the_bound_is_never_taken_and_an_older_one_inside_still_is() -> None:
    assert bump.newest(releases("0.2.0", "0.3.0", "1.0.0", "2.1.0"), "0.2.0", "1") == "0.3.0"


def test_pre_releases_odd_versions_and_yanked_releases_are_never_taken() -> None:
    published = {**releases("0.3.0rc1", "0.3.0.dev1", "0.4.0", yanked=("0.4.0",)), "": []}
    assert bump.newest(published, "0.2.0", "1") is None


def test_add_fragment_writes_a_valid_fragment_and_leaves_pyproject_alone(tmp_path: Path) -> None:
    (tmp_path / "changelog.d").mkdir()
    bump.add_fragment("0.3.0", "0.2.0", root=tmp_path)
    (fragment,) = (tmp_path / "changelog.d").iterdir()
    assert fragment.name == "data-driven-router-0-3-0.changed.md"
    assert changelog.NAME.match(fragment.name)
    text = fragment.read_text(encoding="utf-8")
    assert "0.3.0" in text and "0.2.0" in text and len(text) <= changelog.MAX_CHARS


def test_main_changes_nothing_when_pypi_has_nothing_newer(monkeypatch: pytest.MonkeyPatch) -> None:
    current = bump.locked(bump.LOCK.read_text(encoding="utf-8"))
    monkeypatch.setattr(bump, "releases_on_pypi", lambda: releases(current))
    monkeypatch.setattr(bump, "add_fragment", lambda *_, **__: pytest.fail("added a fragment with nothing newer"))
    assert bump.main([]) == 0


def test_main_writes_the_new_and_old_version_for_the_workflow(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    current = bump.locked(bump.LOCK.read_text(encoding="utf-8"))
    output, added = tmp_path / "output", []
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(bump, "releases_on_pypi", lambda: releases(current, "0.99.0", "1.0.0"))
    monkeypatch.setattr(bump, "add_fragment", lambda version, was: added.append((version, was)))
    assert bump.main([]) == 0
    assert added == [("0.99.0", current)]
    assert capsys.readouterr().out == "0.99.0\n"
    assert output.read_text(encoding="utf-8") == f"version=0.99.0\nwas={current}\n"


def test_verify_passes_only_for_the_locked_version(capsys: pytest.CaptureFixture[str]) -> None:
    current = bump.locked(bump.LOCK.read_text(encoding="utf-8"))
    assert bump.main(["--verify", current]) == 0
    assert bump.main(["--verify", "0.99.0"]) == 1
    assert f"uv.lock holds webrouter-data-driven {current}, not 0.99.0" in capsys.readouterr().out


def test_check_runs_as_its_own_process_and_changes_nothing() -> None:
    before = bump.PYPROJECT.read_text(encoding="utf-8"), bump.LOCK.read_text(encoding="utf-8")
    run = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from scripts import data_driven_bump as b; "
            "b.releases_on_pypi = lambda: {}; sys.exit(b.main(['--check']))",
        ],
        cwd=bump.ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    below = bump.ceiling(before[0])
    assert run.stdout == f"locked {bump.locked(before[1])}, allowed below {below}, newest to take on PyPI none\n"
    assert (bump.PYPROJECT.read_text(encoding="utf-8"), bump.LOCK.read_text(encoding="utf-8")) == before
