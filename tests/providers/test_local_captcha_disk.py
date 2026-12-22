"""What ``solve_captchas`` leaves on disk: nothing that holds the key, however the session ends."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from tests.providers.captcha_extension_helpers import (
    KEY,
    MANIFEST,
    extension,
    no_solver_environment,
    solver_devtools,
    solver_provider,
)
from tests.providers.local_browser_helpers import FakeProcess
from web_router.exceptions import ConfigurationError, ProviderError
from web_router.providers import _local_captcha, _local_cdp, local
from web_router.providers._local_temp_profile import sweep_abandoned
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

launch = local_browser_helpers.launch
saved_profiles = local_browser_helpers.saved_profiles

pytestmark = pytest.mark.usefixtures("no_solver_environment")

SOLVE = BrowserRequest(solve_captchas=True)


@pytest.fixture(autouse=True)
def _unchecked_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_local_captcha, "check_key", lambda solver: None)


def _holding_the_key(folder: Path) -> list[Path]:
    return [path for path in folder.rglob("*") if path.is_file() and KEY.encode() in path.read_bytes()]


def test_a_saved_profile_is_refused_before_the_key_goes_anywhere(
    launch: Any, saved_profiles: Path, extension: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[Any] = []
    monkeypatch.setattr(_local_captcha, "check_key", sent.append)
    with pytest.raises(ConfigurationError, match="does not work with a saved profile"):
        solver_provider(extension).open(BrowserRequest(solve_captchas=True, profile="work", persist_profile=True))
    assert sent == [] and FakeProcess.instances == []
    assert not (saved_profiles / "work").exists()
    assert _holding_the_key(tmp_path) == []


@pytest.mark.parametrize("ending", ["release", "launch-fails", "extension-missing"])
def test_the_key_is_gone_however_the_session_ends(
    ending: str, launch: Any, extension: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held: list[Path] = []
    monkeypatch.setattr(_local_cdp, "LOCAL_CDP_TIMEOUT", 0.3)
    launch["port"] = solver_devtools(*([] if ending == "extension-missing" else [MANIFEST])).port
    start = local.launch

    def started(*args: Any, **kwargs: Any) -> Any:
        held.extend(_holding_the_key(tmp_path))
        if ending == "launch-fails":
            raise PermissionError("not allowed to run")
        return start(*args, **kwargs)

    monkeypatch.setattr(local, "launch", started)
    if ending == "release":
        solver_provider(extension).open(SOLVE).release()
    else:
        with pytest.raises((PermissionError, ProviderError)):
            solver_provider(extension).open(SOLVE)
    assert [path.name for path in held] == ["config.js"]
    assert _holding_the_key(tmp_path) == []


KILLED_WHILE_STARTING = """
import os, sys
from web_router.providers import _captcha_extension, _local_captcha, local
from web_router.types import BrowserRequest

_local_captcha.check_key = lambda solver: None
stage, key, folder, python = sys.argv[1:]
if stage == "staging":
    write = _captcha_extension._write_settings
    _captcha_extension._write_settings = lambda *args: (write(*args), os._exit(9))
else:
    local.launch = lambda *args, **kwargs: os._exit(9)
settings = {"api_key": key, "extension_path": folder}
local.LocalBrowserProvider(executable_path=python, captcha_solver=settings).open(BrowserRequest(solve_captchas=True))
"""


@pytest.mark.parametrize("stage", ["staging", "launching"])
def test_a_key_left_by_a_process_killed_before_launch_is_swept(stage: str, extension: Path, tmp_path: Path) -> None:
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    folders = {name: str(sessions) for name in ("TMPDIR", "TEMP", "TMP")}
    command = [sys.executable, "-c", KILLED_WHILE_STARTING, stage, KEY, str(extension), sys.executable]
    killed = subprocess.run(command, env={**os.environ, **folders}, capture_output=True, text=True, timeout=60)
    assert killed.returncode == 9, killed.stderr
    assert len(_holding_the_key(sessions)) == 1

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(tempfile, "tempdir", str(sessions))
        sweep_abandoned()

    assert list(sessions.iterdir()) == []


def test_no_key_is_written_when_the_owner_cannot_be_recorded(
    launch: Any, extension: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged: list[Any] = []

    def refuse(root: Path, browser_pid: int) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(_local_captcha, "write_owner", refuse)
    monkeypatch.setattr(_local_captcha, "stage_extension", lambda *args: staged.append(args))
    with pytest.raises(ConfigurationError, match="No space left on device"):
        solver_provider(extension).open(SOLVE)
    assert staged == [] and FakeProcess.instances == []
