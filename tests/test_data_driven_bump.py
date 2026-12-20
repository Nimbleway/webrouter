"""The scheduled bump's script: it reads the ``webrouter-data-driven`` pin, moves it, and adds a changelog fragment."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import changelog
from scripts import data_driven_bump as bump

PYPROJECT = 'dependencies = [\n    "httpx>=0.27",\n    "webrouter-data-driven==0.2.0",\n]\n'


def test_the_repository_pins_one_version() -> None:
    assert bump.pinned(bump.PYPROJECT.read_text(encoding="utf-8"))


@pytest.mark.parametrize("text", ["dependencies = []\n", PYPROJECT + PYPROJECT])
def test_no_pin_or_two_pins_is_refused(text: str) -> None:
    with pytest.raises(ValueError, match="expected one"):
        bump.pinned(text)


@pytest.mark.parametrize(
    ("latest", "current", "expected"),
    [("0.3.0", "0.2.0", True), ("0.10.0", "0.9.1", True), ("0.2.0", "0.2.0", False), ("0.1.9", "0.2.0", False)],
)
def test_newer_compares_releases_by_number(latest: str, current: str, expected: bool) -> None:
    assert bump.newer(latest, current) is expected


@pytest.mark.parametrize("latest", ["0.3.0rc1", "0.3.0.dev1", ""])
def test_a_pre_release_or_odd_version_is_never_newer(latest: str) -> None:
    assert not bump.newer(latest, "0.2.0")


def test_bump_moves_the_pin_and_adds_a_valid_fragment(tmp_path: Path) -> None:
    (tmp_path / "changelog.d").mkdir()
    (tmp_path / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    assert bump.bump("0.3.0", root=tmp_path) == "0.2.0"
    assert bump.pinned((tmp_path / "pyproject.toml").read_text(encoding="utf-8")) == "0.3.0"
    assert '"httpx>=0.27"' in (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    (fragment,) = (tmp_path / "changelog.d").iterdir()
    assert fragment.name == "data-driven-router-0-3-0.changed.md"
    assert changelog.NAME.match(fragment.name)
    text = fragment.read_text(encoding="utf-8")
    assert "0.3.0" in text and "0.2.0" in text and len(text) <= changelog.MAX_CHARS


def test_main_changes_nothing_when_pypi_has_nothing_newer(monkeypatch: pytest.MonkeyPatch) -> None:
    current = bump.pinned(bump.PYPROJECT.read_text(encoding="utf-8"))
    monkeypatch.setattr(bump, "latest_on_pypi", lambda: current)
    monkeypatch.setattr(bump, "bump", lambda version, root=bump.ROOT: pytest.fail("bumped with nothing newer"))
    assert bump.main([]) == 0
