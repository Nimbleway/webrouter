"""The scheduled bump's script: it reads the locked ``webrouter-data-driven`` and describes uv's move of it."""

from __future__ import annotations

from pathlib import Path

import pytest

from scripts import changelog
from scripts import data_driven_bump as bump

LOCK = (
    '[[package]]\nname = "httpx"\nversion = "0.28.1"\n\n[[package]]\nname = "webrouter-data-driven"\nversion = "{}"\n'
)


@pytest.mark.parametrize("text", ['[[package]]\nname = "httpx"\nversion = "0.28.1"\n', LOCK.format("0.2.0") * 2])
def test_no_or_two_locked_packages_are_refused(text: str) -> None:
    with pytest.raises(ValueError, match="expected one"):
        bump.locked(text)


def test_the_locked_version_is_read_from_uv_lock() -> None:
    assert bump.locked(LOCK.format("0.2.1")) == "0.2.1"


def test_add_fragment_writes_a_valid_fragment(tmp_path: Path) -> None:
    (tmp_path / "changelog.d").mkdir()
    bump.add_fragment("0.3.0", "0.2.0", root=tmp_path)
    (fragment,) = (tmp_path / "changelog.d").iterdir()
    assert fragment.name == "data-driven-router-0-3-0.changed.md"
    assert changelog.NAME.match(fragment.name)
    text = fragment.read_text(encoding="utf-8")
    assert "0.3.0" in text and "0.2.0" in text and len(text) <= changelog.MAX_CHARS


def test_locked_prints_the_locked_version(capsys: pytest.CaptureFixture[str]) -> None:
    assert bump.main(["--locked"]) == 0
    assert capsys.readouterr().out == bump.locked(bump.LOCK.read_text(encoding="utf-8")) + "\n"


def test_a_lock_uv_did_not_move_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(bump, "add_fragment", lambda *_, **__: pytest.fail("added a fragment with nothing moved"))
    assert bump.main(["--was", bump.locked(bump.LOCK.read_text(encoding="utf-8"))]) == 0
    assert capsys.readouterr().out == ""
    assert not output.exists()


def test_a_moved_lock_writes_the_new_and_old_version_for_the_workflow(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    current = bump.locked(bump.LOCK.read_text(encoding="utf-8"))
    output, added = tmp_path / "output", []
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(bump, "add_fragment", lambda version, was: added.append((version, was)))
    assert bump.main(["--was", "0.0.1"]) == 0
    assert added == [(current, "0.0.1")]
    assert capsys.readouterr().out == f"{current}\n"
    assert output.read_text(encoding="utf-8") == f"version={current}\nwas=0.0.1\n"
