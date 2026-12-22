"""A local browser does not outlive the process that launched it, and its profile does not outlive either.

The first test launches a stand-in browser, a short Python script that does what Chromium does with
``--remote-debugging-pipe``: it announces a port, then exits once fd 3 reaches end of file. So the pipe
plumbing is tested for real, with no Chromium installed. The sweep tests use the fake process of
``local_browser_helpers`` and a dead PID.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from tests.providers.local_browser_helpers import eventually, needs_browser
from web_router import WebRouter
from web_router.constants import LOCAL_BROWSER_PROFILE_DIR, LOCAL_BROWSER_TEMP_PREFIX
from web_router.constants_local import LOCAL_BROWSER_OWNER_FILE
from web_router.exceptions import ProviderError
from web_router.providers import _local_lifeline, _local_temp_profile, local
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

launch = local_browser_helpers.launch
saved_profiles = local_browser_helpers.saved_profiles

_POPEN = subprocess.Popen  # the real one: the launch fixture replaces subprocess.Popen for the browser

posix_only = pytest.mark.skipif(os.name != "posix", reason="the lifeline pipe is POSIX-only")

_STAND_IN_BROWSER = textwrap.dedent(
    """\
    #!{python}
    import os, sys, time
    profile = next(a for a in sys.argv if a.startswith("--user-data-dir=")).split("=", 1)[1]
    os.makedirs(profile, exist_ok=True)
    with open(os.path.join(profile, "DevToolsActivePort"), "w") as f:
        f.write("61860\\n/devtools/browser/stand-in\\n")
    if "--remote-debugging-pipe" not in sys.argv:
        time.sleep(600)  # like Chromium without the pipe: runs until something stops it
    os.fstat(4)  # Chromium refuses to start without its answer pipe.
    while os.read(3, 1024):
        pass
    """
)

_OWNER = textwrap.dedent(
    """
    import asyncio, json, sys, time
    loop = asyncio.new_event_loop() if sys.argv[2] == "event loop" else None  # its selector takes fd 3
    from web_router.providers.local import LocalBrowserProvider
    from web_router.types import BrowserRequest
    session = LocalBrowserProvider(executable_path=sys.argv[1]).open(BrowserRequest())
    print(json.dumps(session.session.raw), flush=True)
    time.sleep(600)
    """
)


def _gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def _dead_pid() -> int:
    process = _POPEN([sys.executable, "-c", ""])
    process.wait()
    return process.pid


@pytest.fixture
def stand_in(tmp_path: Path) -> str:
    browser = tmp_path / "chrome"
    browser.write_text(_STAND_IN_BROWSER.format(python=sys.executable))
    browser.chmod(0o755)
    return str(browser)


@posix_only
@pytest.mark.parametrize("holding", ["event loop", "nothing"])
def test_a_browser_stops_when_its_owner_is_killed_outright(stand_in: str, holding: str) -> None:
    # On macOS an event loop's kqueue at fd 3 is closed by the fork, so a launch that named fd 3 failed there.
    owner = subprocess.Popen([sys.executable, "-c", _OWNER, stand_in, holding], stdout=subprocess.PIPE, text=True)
    assert owner.stdout is not None
    raw = json.loads(owner.stdout.readline())
    try:
        assert not _gone(raw["pid"])

        owner.send_signal(signal.SIGKILL)  # runs no Python cleanup at all
        owner.wait()

        assert eventually(lambda: _gone(raw["pid"]), within=10)
    finally:
        owner.kill()
        if not _gone(raw["pid"]):
            os.kill(raw["pid"], signal.SIGKILL)
        shutil.rmtree(Path(raw["user_data_dir"]).parent, ignore_errors=True)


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


@pytest.mark.browser
@needs_browser
@posix_only
def test_a_browser_whose_owner_is_killed_stops_and_the_next_launch_removes_its_profile() -> None:
    script = textwrap.dedent(
        """
        import json, time
        from web_router import WebRouter
        browser = WebRouter("local").open_browser()
        print(json.dumps(browser.session.raw), flush=True)
        time.sleep(600)
        """
    )
    owner = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, text=True)
    assert owner.stdout is not None
    raw = json.loads(owner.stdout.readline())
    owner.kill()  # SIGKILL: no atexit, no finalizer
    owner.wait()

    assert eventually(lambda: _gone(raw["pid"]), within=15)
    with WebRouter("local").open_browser():
        assert not Path(raw["user_data_dir"]).parent.exists()


def test_a_profile_from_another_pid_namespace_is_kept(launch: Any, tmp_path: Path) -> None:
    # Its PIDs are numbered in another container's namespace, so "exited" here says nothing about them there.
    kept = _left_behind(tmp_path / "profiles", _dead_pid(), _dead_pid(), namespace="pid:[1]")

    LocalBrowserProvider().open(BrowserRequest()).release()

    assert kept.exists()
    shutil.rmtree(kept)


@posix_only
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


@posix_only
def test_a_session_leaves_no_descriptor_open_once_released(stand_in: str) -> None:
    provider = LocalBrowserProvider(executable_path=stand_in)
    before = len(os.listdir("/dev/fd"))

    browser = provider.open(BrowserRequest())
    assert len(os.listdir("/dev/fd")) == before + 1, "only the lifeline is held while the browser runs"
    browser.release()

    assert len(os.listdir("/dev/fd")) == before


@posix_only
@pytest.mark.parametrize("failure", ["cannot be run", "exits at once"])
def test_a_browser_that_fails_to_start_closes_its_lifeline(
    launch: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    monkeypatch.setattr(subprocess, "Popen", _POPEN)
    browser = tmp_path / "broken"
    browser.write_text("#!/bin/sh\nexit 1\n")
    browser.chmod(0o755)
    if failure == "cannot be run":
        monkeypatch.setattr(_local_lifeline, "LOCAL_BROWSER_PIPE_SHELL", str(tmp_path / "no-shell"))
    before = len(os.listdir("/dev/fd"))

    # The error is held, as a caller logging it would: its traceback keeps the process object from being collected.
    with pytest.raises((OSError, ProviderError)) as held:
        LocalBrowserProvider(executable_path=str(browser)).open(BrowserRequest())

    assert len(os.listdir("/dev/fd")) == before, held.value


@posix_only
def test_a_browser_that_survives_being_killed_still_loses_its_lifeline(launch: Any) -> None:
    # The provider keeps the session to retry, so nothing else would close the pipe: the last thing that can end it.
    launch["undying"] = True
    browser = LocalBrowserProvider().open(BrowserRequest())

    with pytest.raises(ProviderError):
        browser.release()

    assert local_browser_helpers.FakeProcess.instances[-1].stdin.closed  # type: ignore[union-attr]


@posix_only
def test_a_saved_profile_is_closed_gracefully_before_its_lifeline(
    launch: Any, saved_profiles: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Closing the lifeline first would make the browser exit on its own, before the close that flushes the profile.
    lifeline_closed: list[bool] = []
    monkeypatch.setattr(local, "close_browser", lambda process, _: lifeline_closed.append(process.stdin.closed))

    WebRouter().open_browser("local", profile="work", persist_profile=True).release()

    assert lifeline_closed == [False]
    assert local_browser_helpers.FakeProcess.instances[-1].stdin.closed  # type: ignore[union-attr]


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
