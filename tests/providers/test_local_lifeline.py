"""A local browser does not outlive the process that launched it, and its profile does not outlive either.

The first test launches a stand-in browser, a short Python script that does what Chromium does with
``--remote-debugging-pipe``: it announces a port, then exits once fd 3 reaches end of file. So the pipe
plumbing is tested for real, with no Chromium installed. The sweep tests use the fake process of
``local_browser_helpers`` and a dead PID.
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
from tests.providers.local_browser_helpers import eventually, needs_browser
from web_router import WebRouter
from web_router.constants import LOCAL_BROWSER_PROFILE_DIR, LOCAL_BROWSER_TEMP_PREFIX
from web_router.constants_local import LOCAL_BROWSER_OWNER_FILE
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

launch = local_browser_helpers.launch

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
    import json, sys, time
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


@posix_only
def test_a_browser_stops_when_its_owner_is_killed_outright(tmp_path: Path) -> None:
    browser = tmp_path / "chrome"
    browser.write_text(_STAND_IN_BROWSER.format(python=sys.executable))
    browser.chmod(0o755)
    owner = subprocess.Popen([sys.executable, "-c", _OWNER, str(browser)], stdout=subprocess.PIPE, text=True)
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


def _left_behind(profiles: Path, owner: int, browser: int) -> Path:
    root = profiles / f"{LOCAL_BROWSER_TEMP_PREFIX}left"
    (root / LOCAL_BROWSER_PROFILE_DIR).mkdir(parents=True)
    (root / LOCAL_BROWSER_OWNER_FILE).write_text(json.dumps([owner, browser]))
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
        assert recorded == [os.getpid(), raw["pid"]]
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
