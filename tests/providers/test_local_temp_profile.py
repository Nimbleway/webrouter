"""Removing a local browser's temporary profile: at release, while a helper may still be writing, and by the sweep.

The sweep tests use the fake process of ``local_browser_helpers`` and PIDs of processes that have ended.
"""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from web_router.constants import LOCAL_BROWSER_PROFILE_DIR, LOCAL_BROWSER_TEMP_PREFIX
from web_router.constants_local import LOCAL_BROWSER_OWNER_FILE, LOCAL_PROFILE_REMOVE_RETRIES
from web_router.providers import _local_temp_profile
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

launch = local_browser_helpers.launch

_POPEN = subprocess.Popen  # the real one: the launch fixture replaces subprocess.Popen for the browser


def _rmtree_not_empty(monkeypatch: pytest.MonkeyPatch, times: int) -> list[Path]:
    """Make removal find the folder not yet empty ``times`` times, as a late-writing helper would, then work."""
    attempts: list[Path] = []
    real = _local_temp_profile.shutil.rmtree

    def rmtree(path: Any) -> None:
        attempts.append(Path(path))
        if len(attempts) <= times:
            raise OSError(errno.ENOTEMPTY, "Directory not empty", str(path))
        real(path)

    monkeypatch.setattr(_local_temp_profile.shutil, "rmtree", rmtree)
    monkeypatch.setattr(_local_temp_profile.time, "sleep", lambda _seconds: None)
    return attempts


def test_a_profile_still_being_written_is_removed_on_a_later_try(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "profile"
    (root / "Default").mkdir(parents=True)
    attempts = _rmtree_not_empty(monkeypatch, times=2)

    assert _local_temp_profile.remove_profile(root) is None
    assert not root.exists()
    assert len(attempts) == 4  # two refusals, then the browser's own folder and the root with its owner record


def test_a_profile_that_never_empties_is_reported_after_the_last_try(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "profile"
    root.mkdir()
    attempts = _rmtree_not_empty(monkeypatch, times=LOCAL_PROFILE_REMOVE_RETRIES + 1)

    error = _local_temp_profile.remove_profile(root)

    assert error is not None and error.errno == errno.ENOTEMPTY
    assert len(attempts) == LOCAL_PROFILE_REMOVE_RETRIES + 1


def test_any_other_failure_is_reported_at_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    attempts: list[Path] = []

    def rmtree(path: Any) -> None:
        attempts.append(Path(path))
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(_local_temp_profile.shutil, "rmtree", rmtree)

    assert isinstance(_local_temp_profile.remove_profile(tmp_path), PermissionError)
    assert attempts == [tmp_path / "profile"]  # the browser's own folder comes first, and its failure ends the try


def _dead_pid() -> int:
    process = _POPEN([sys.executable, "-c", ""])
    process.wait()
    return process.pid


def _left_behind(profiles: Path, owner: int, browser: int, namespace: str | None = None) -> Path:
    root = profiles / f"{LOCAL_BROWSER_TEMP_PREFIX}left"
    (root / LOCAL_BROWSER_PROFILE_DIR).mkdir(parents=True)
    namespace = _local_temp_profile._pid_namespace() if namespace is None else namespace
    (root / LOCAL_BROWSER_OWNER_FILE).write_text(json.dumps([owner, browser, namespace]))
    return root


def test_a_launch_removes_profiles_whose_owner_and_browser_both_exited(launch: Any, tmp_path: Path) -> None:
    abandoned = _left_behind(tmp_path / "profiles", _dead_pid(), _dead_pid())

    LocalBrowserProvider().open(BrowserRequest()).release()

    assert not abandoned.exists()


@pytest.mark.parametrize("living", ["owner", "browser"])
def test_a_profile_still_in_use_is_kept(launch: Any, tmp_path: Path, living: str) -> None:
    alive, dead = os.getpid(), _dead_pid()
    kept = _left_behind(tmp_path / "profiles", *((alive, dead) if living == "owner" else (dead, alive)))

    LocalBrowserProvider().open(BrowserRequest()).release()

    assert kept.exists()
    shutil.rmtree(kept)


def test_a_profile_without_an_owner_record_is_kept(launch: Any, tmp_path: Path) -> None:
    unknown = tmp_path / "profiles" / f"{LOCAL_BROWSER_TEMP_PREFIX}unknown"
    unknown.mkdir()

    LocalBrowserProvider().open(BrowserRequest()).release()

    assert unknown.exists()
    unknown.rmdir()


def test_a_launch_records_its_owner_and_browser(launch: Any) -> None:
    browser = LocalBrowserProvider().open(BrowserRequest())
    raw: dict[str, Any] = browser.session.raw  # type: ignore[assignment]
    try:
        recorded = json.loads((Path(raw["user_data_dir"]).parent / LOCAL_BROWSER_OWNER_FILE).read_text())
        assert recorded == [os.getpid(), raw["pid"], _local_temp_profile._pid_namespace()]
    finally:
        browser.release()


def test_a_profile_from_another_pid_namespace_is_kept(launch: Any, tmp_path: Path) -> None:
    # Its PIDs are numbered in another container's namespace, so "exited" here says nothing about them there.
    kept = _left_behind(tmp_path / "profiles", _dead_pid(), _dead_pid(), namespace="pid:[1]")

    LocalBrowserProvider().open(BrowserRequest()).release()

    assert kept.exists()
    shutil.rmtree(kept)


@pytest.mark.skipif(os.name != "posix", reason="Windows has no uid")
def test_another_users_profile_is_kept(launch: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    kept = _left_behind(tmp_path / "profiles", _dead_pid(), _dead_pid())
    monkeypatch.setattr(_local_temp_profile.os, "getuid", lambda: os.stat(kept).st_uid + 1)

    LocalBrowserProvider().open(BrowserRequest()).release()

    assert kept.exists()
    shutil.rmtree(kept)


def test_a_profile_whose_owner_could_not_be_recorded_is_logged(
    launch: Any, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def refuse(*args: Any, **kwargs: Any) -> int:
        raise OSError(28, "No space left on device")

    with monkeypatch.context() as patched, caplog.at_level(logging.WARNING, logger=_local_temp_profile.__name__):
        patched.setattr(Path, "replace", refuse)
        browser = LocalBrowserProvider().open(BrowserRequest())
    browser.release()

    assert "No space left on device" in caplog.text


def test_a_profile_removed_only_partway_can_still_be_swept(
    launch: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    rmtree = shutil.rmtree

    def helper_still_writing(path: Path, *args: Any, **kwargs: Any) -> None:
        if Path(path).name == LOCAL_BROWSER_PROFILE_DIR:
            raise OSError(39, "Directory not empty")
        rmtree(path, *args, **kwargs)

    provider = LocalBrowserProvider()
    browser = provider.open(BrowserRequest())
    root = Path(browser.session.raw["user_data_dir"]).parent  # type: ignore[index]
    with monkeypatch.context() as patched, pytest.warns(RuntimeWarning):
        patched.setattr(_local_temp_profile.shutil, "rmtree", helper_still_writing)
        browser.release()

    assert (root / LOCAL_BROWSER_OWNER_FILE).exists()
    provider.release(browser.session_id)  # the provider kept the session to retry the removal
    assert not root.exists()


def test_the_sweep_removes_the_owner_record_last(launch: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    abandoned = _left_behind(tmp_path / "profiles", _dead_pid(), _dead_pid())
    rmtree, writing = shutil.rmtree, [True]

    def helper_still_writing(path: Path, *args: Any, **kwargs: Any) -> None:
        if writing and Path(path) == abandoned / LOCAL_BROWSER_PROFILE_DIR:
            raise OSError(39, "Directory not empty")
        rmtree(path, *args, **kwargs)

    monkeypatch.setattr(_local_temp_profile.shutil, "rmtree", helper_still_writing)
    LocalBrowserProvider().open(BrowserRequest()).release()
    writing.clear()

    assert (abandoned / LOCAL_BROWSER_OWNER_FILE).exists()
    LocalBrowserProvider().open(BrowserRequest()).release()  # the next launch finishes the job
    assert not abandoned.exists()
