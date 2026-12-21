"""The named-path lookup local, obscura and lightpanda share."""

from __future__ import annotations

from pathlib import Path

import pytest

from web_router.exceptions import ConfigurationError
from web_router.providers._executable import named_executable


def _bad(path: str, source: str) -> str:
    return f"{path} from {source}"


def _executable(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("")
    path.chmod(0o755)
    return path


def test_a_home_relative_path_is_expanded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    binary = _executable(tmp_path / "bin" / "tool")
    monkeypatch.setenv("HOME", str(tmp_path))
    assert named_executable([("~/bin/tool", "option")], _bad) == str(binary)


def test_the_first_named_value_wins_and_a_bad_one_is_not_skipped(tmp_path: Path) -> None:
    first, second = _executable(tmp_path / "first"), _executable(tmp_path / "second")
    assert named_executable([(str(first), "option"), (str(second), "VAR")], _bad) == str(first)
    with pytest.raises(ConfigurationError, match="missing from option"):
        named_executable([(str(tmp_path / "missing"), "option"), (str(second), "VAR")], _bad)
    assert named_executable([(None, "option"), ("", "VAR")], _bad) is None
