"""A local browser does not outlive the process that launched it.

Most tests launch a stand-in browser, a short Python script that does what Chromium does with
``--remote-debugging-pipe``: it announces a port, then exits once fd 3 reaches end of file. So the pipe
plumbing is tested for real, with no Chromium installed.
"""

from __future__ import annotations

import json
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
from tests.providers.local_browser_helpers import eventually, gone, needs_browser
from web_router import WebRouter
from web_router.exceptions import ProviderError
from web_router.providers import _local_lifeline, local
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
    with open(os.path.join(profile, "stand-in"), "w") as f:
        f.write(f"{{os.getpid()}} {{os.path.samestat(os.fstat(0), os.stat(os.devnull))}}")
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
        assert not gone(raw["pid"])

        owner.send_signal(signal.SIGKILL)  # runs no Python cleanup at all
        owner.wait()

        assert eventually(lambda: gone(raw["pid"]), within=10)
    finally:
        owner.kill()
        if not gone(raw["pid"]):
            os.kill(raw["pid"], signal.SIGKILL)
        shutil.rmtree(Path(raw["user_data_dir"]).parent, ignore_errors=True)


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

    assert eventually(lambda: gone(raw["pid"]), within=15)
    with WebRouter("local").open_browser():
        assert not Path(raw["user_data_dir"]).parent.exists()


@posix_only
def test_the_launch_hands_over_its_pid_and_keeps_only_the_lifeline_open(stand_in: str) -> None:
    with LocalBrowserProvider(executable_path=stand_in).open(BrowserRequest()) as browser:
        raw: dict[str, Any] = browser.session.raw  # type: ignore[assignment]
        report = Path(raw["user_data_dir"]) / "stand-in"
        # Its PID is the one the provider stops and records, and its stdin is not a second hold on the pipe.
        assert eventually(lambda: report.exists() and report.read_text() == f"{raw['pid']} True")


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
