"""What ``solve_captchas`` puts on disk: never the key, and an extension that goes however the session ends."""

from __future__ import annotations

import gc
import os
import re
import shutil
import signal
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
    SITE,
    extension,
    no_solver_environment,
    solver_devtools,
    solver_provider,
)
from tests.providers.local_browser_helpers import FakeProcess
from web_router.constants_captcha import EXTENSION_PLACEHOLDER_KEY
from web_router.exceptions import ConfigurationError, ProviderError
from web_router.providers import _local_captcha, _local_cdp, _local_lifeline, _local_temp_profile, local
from web_router.providers._local_temp_profile import sweep_abandoned
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

launch = local_browser_helpers.launch
saved_profiles = local_browser_helpers.saved_profiles

pytestmark = pytest.mark.usefixtures("no_solver_environment")

SOLVE = BrowserRequest(solve_captchas=True)


@pytest.fixture(autouse=True)
def _unchecked_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(_local_captcha, "check_key", lambda solver: None)


def _staged_in(folder: Path) -> list[Path]:
    """The settings files of the extensions staged under ``folder``, once no file there turned out to hold the key."""
    held = {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}
    assert [path for path, content in held.items() if KEY.encode() in content] == []
    return [path for path, content in held.items() if EXTENSION_PLACEHOLDER_KEY.encode() in content]


def test_a_saved_profile_is_refused_before_the_key_goes_anywhere(
    launch: Any, saved_profiles: Path, extension: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[Any] = []
    monkeypatch.setattr(_local_captcha, "check_key", sent.append)
    with pytest.raises(ConfigurationError, match="does not work with a saved profile"):
        solver_provider(extension).open(BrowserRequest(solve_captchas=True, profile="work", persist_profile=True))
    assert sent == [] and FakeProcess.instances == []
    assert not (saved_profiles / "work").exists()
    assert _staged_in(tmp_path) == []


def test_windows_is_refused_before_the_key_goes_anywhere(
    launch: Any, extension: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    done: list[Any] = []
    monkeypatch.setattr(_local_captcha, "check_key", done.append)
    monkeypatch.setattr(local.tempfile, "mkdtemp", lambda **kwargs: done.append("folder"))
    monkeypatch.setattr(_local_captcha.sys, "platform", "win32")
    with pytest.raises(ConfigurationError, match="does not work on Windows"):
        solver_provider(extension).open(SOLVE)
    assert done == [] and FakeProcess.instances == []
    assert _staged_in(tmp_path) == []


@pytest.mark.parametrize("ending", ["release", "launch-fails", "extension-missing"])
def test_the_extension_is_gone_and_the_key_never_there_however_the_session_ends(
    ending: str, launch: Any, extension: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    held: list[Path] = []
    monkeypatch.setattr(_local_cdp, "LOCAL_CDP_TIMEOUT", 0.3)
    launch["port"] = solver_devtools(*([] if ending == "extension-missing" else [MANIFEST])).port
    start = local.launch

    def started(*args: Any, **kwargs: Any) -> Any:
        held.extend(_staged_in(tmp_path))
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
    assert _staged_in(tmp_path) == []


KILLED_WHILE_STARTING = """
import os, sys
from web_router.providers import _captcha_extension, _local_captcha, local
from web_router.types import BrowserRequest

_local_captcha.check_key = lambda solver: None
stage, key, folder, python = sys.argv[1:]
if stage == "recording":
    local.record_browser = lambda *args: os._exit(9)
elif stage == "staging":
    write = _captcha_extension._write_settings
    _captcha_extension._write_settings = lambda *args: (write(*args), os._exit(9))
else:
    local.launch = lambda *args, **kwargs: os._exit(9)
settings = {"api_key": key, "sites": ["example.com"], "extension_path": folder}
local.LocalBrowserProvider(executable_path=python, captcha_solver=settings).open(BrowserRequest(solve_captchas=True))
"""


def _kill_while_starting(stage: str, sessions: Path, extension: Path, browser: str) -> None:
    folders = {name: str(sessions) for name in ("TMPDIR", "TEMP", "TMP")}
    command = [sys.executable, "-c", KILLED_WHILE_STARTING, stage, KEY, str(extension), browser]
    killed = subprocess.run(command, env={**os.environ, **folders}, capture_output=True, text=True, timeout=60)
    assert killed.returncode == 9, killed.stderr


@pytest.mark.parametrize("stage", ["staging", "launching"])
def test_an_extension_left_by_a_process_killed_before_launch_is_swept(
    stage: str, extension: Path, tmp_path: Path
) -> None:
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    _kill_while_starting(stage, sessions, extension, sys.executable)
    assert len(_staged_in(sessions)) == 1

    with pytest.MonkeyPatch.context() as patched:
        patched.setattr(tempfile, "tempdir", str(sessions))
        sweep_abandoned()

    assert list(sessions.iterdir()) == []


def test_nothing_is_staged_when_the_owner_cannot_be_recorded(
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


def _removal_failing(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    """Removing a folder whose name starts with one of ``names`` fails, as one held open on Windows does."""
    real = _local_temp_profile.shutil.rmtree

    def rmtree(path: Any, *args: Any, **kwargs: Any) -> None:
        if Path(path).name.startswith(names):
            raise PermissionError(13, "in use", str(path))
        real(path, *args, **kwargs)

    monkeypatch.setattr(_local_temp_profile.shutil, "rmtree", rmtree)


def test_a_profile_that_cannot_be_removed_does_not_keep_the_extension(
    launch: Any, extension: Path, tmp_path: Path
) -> None:
    launch["port"] = solver_devtools(MANIFEST).port
    provider = solver_provider(extension)
    browser = provider.open(SOLVE)
    with pytest.MonkeyPatch.context() as patched, pytest.warns(RuntimeWarning, match="could not be removed"):
        _removal_failing(patched, "profile")
        browser.release()
    assert _staged_in(tmp_path) == []
    provider.close()


def test_an_extension_left_by_a_failed_start_is_removed_by_close(
    launch: Any, extension: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_local_cdp, "LOCAL_CDP_TIMEOUT", 0.3)
    launch["port"] = solver_devtools().port
    provider = solver_provider(extension)
    with (
        pytest.MonkeyPatch.context() as patched,
        pytest.warns(RuntimeWarning, match="could not be removed"),
        pytest.raises(ProviderError),
    ):
        _removal_failing(patched, "extensions")
        provider.open(SOLVE)
    assert len(_staged_in(tmp_path)) == 1
    provider.close()
    assert _staged_in(tmp_path) == []


@pytest.mark.parametrize("ending", ["release", "exit"])
def test_an_extension_that_stays_is_reported_with_its_folder(ending: str, launch: Any, extension: Path) -> None:
    launch["port"] = solver_devtools(MANIFEST).port
    launch["undying"] = ending == "release"
    provider = solver_provider(extension)
    browser = provider.open(SOLVE)
    root = next(iter(provider._sessions.values())).root
    with pytest.MonkeyPatch.context() as patched, pytest.warns(RuntimeWarning, match=re.escape(str(root))):
        _removal_failing(patched, "extensions")
        if ending == "exit":
            provider._finalizer()
        else:
            with pytest.raises(ProviderError):
                browser.release()
    shutil.rmtree(root)
    with pytest.warns(ResourceWarning):  # Here, and not during whichever test runs when it is collected.
        del browser
        gc.collect()


def test_nothing_is_staged_when_linux_does_not_name_the_pid_namespace(
    launch: Any, extension: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    staged: list[Any] = []
    monkeypatch.setattr(_local_captcha, "stage_extension", lambda *args: staged.append(args))
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setattr(_local_temp_profile, "LOCAL_BOOT_ID_FILE", str(tmp_path / "masked"))
    with pytest.raises(ConfigurationError, match="PID namespace"):
        solver_provider(extension).open(SOLVE)
    assert staged == [] and FakeProcess.instances == []


STAND_IN = """#!/bin/sh
trap '' TERM
for argument; do
  case $argument in --user-data-dir=*) mkdir -p "${argument#*=}"; echo $$ > "${argument#*=}/pid" ;; esac
done
while :; do sleep 0.05; done
"""


def _stand_in(folder: Path) -> str:
    """A browser that notes its PID in its profile and outlives both its launcher and a request to stop."""
    browser = folder / "browser"
    browser.write_text(STAND_IN)
    browser.chmod(0o755)
    return str(browser)


def _noted_pid(sessions: Path) -> int:
    def noted() -> list[str]:
        return [text for path in sessions.glob("*/profile/pid") if (text := path.read_text().strip())]

    assert local_browser_helpers.eventually(noted, within=10)
    return int(noted()[0])


@pytest.mark.skipif(os.name != "posix", reason="the stand-in browser is a shell script")
def test_a_kill_before_the_browser_is_recorded_leaves_its_profile_and_no_extension(
    extension: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    _kill_while_starting("recording", sessions, extension, _stand_in(tmp_path))
    pid = _noted_pid(sessions)
    try:
        monkeypatch.setattr(tempfile, "tempdir", str(sessions))
        (held,) = _staged_in(sessions)
        with monkeypatch.context() as patched:
            _removal_failing(patched, "extensions")
            sweep_abandoned()
        assert "solver's extension" in caplog.text and str(held.parents[2]) in caplog.text

        sweep_abandoned()
        assert _staged_in(sessions) == []
        assert not _local_temp_profile.process_exited(pid) and _noted_pid(sessions) == pid

        caplog.clear()
        sweep_abandoned()
        assert caplog.text == ""
    finally:
        os.kill(pid, signal.SIGKILL)


@pytest.mark.skipif(os.name != "posix", reason="the stand-in browser is a shell script")
def test_a_browser_whose_pid_cannot_be_recorded_is_never_swept_and_does_not_stay(
    extension: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sessions = tmp_path / "sessions"
    sessions.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(sessions))
    monkeypatch.setattr(_local_lifeline, "LOCAL_BROWSER_TERMINATE_TIMEOUT", 0.2)
    exited, write = _local_temp_profile.process_exited, _local_captcha.write_owner
    started: list[int] = []

    def full_disk(root: Path, pid: int) -> None:
        if pid == os.getpid():
            write(root, pid)
            return
        started.append(_noted_pid(sessions))
        # Another process sweeps, after this one was killed and while the browser still runs.
        monkeypatch.setattr(_local_temp_profile, "process_exited", lambda pid: pid == os.getpid() or exited(pid))
        sweep_abandoned()
        assert not exited(pid) and _noted_pid(sessions) == pid
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(_local_captcha, "write_owner", full_disk)
    provider = LocalBrowserProvider(
        executable_path=_stand_in(tmp_path),
        captcha_solver={"api_key": KEY, "sites": [SITE], "extension_path": extension},
    )
    with pytest.raises(ConfigurationError, match="No space left on device"):
        provider.open(SOLVE)
    assert exited(started[0]) and list(sessions.iterdir()) == []


def test_an_extension_left_by_a_failed_launch_is_logged_with_its_folder(
    launch: Any, extension: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise PermissionError("not allowed to run")

    monkeypatch.setattr(local, "launch", refuse)
    provider = solver_provider(extension)
    with pytest.MonkeyPatch.context() as patched, pytest.raises(ProviderError):
        _removal_failing(patched, "extensions")
        provider.open(SOLVE)
    (left,) = _staged_in(tmp_path)
    root = left.parents[3]
    assert str(root) in caplog.text and "by hand" in caplog.text
    shutil.rmtree(root)
