"""Shared browser process fixtures and capability checks."""

from __future__ import annotations

import io
import os
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, ClassVar

import pytest

from web_router.constants import ENV_LOCAL_BROWSER_PATH, LOCAL_BROWSER_TEMP_PREFIX, LOCAL_DEVTOOLS_PORT_FILE
from web_router.exceptions import ConfigurationError
from web_router.providers import local
from web_router.providers.local import find_browser

BROWSER_GUID = "4c837e26-20e7-431d-92a8-7307962392f9"
PORT = 61860


class FakeProcess:
    """Stands in for the browser: announces itself the way the test asks, then waits to be stopped."""

    instances: ClassVar[list[FakeProcess]] = []

    def __init__(
        self,
        command: list[str],
        *,
        announce: str,
        exit_code: int | None,
        stubborn: bool,
        undying: bool,
        port: int,
        **kwargs: Any,
    ) -> None:
        self.command = command
        self.env: dict[str, str] | None = kwargs.get("env")
        self.pid = 4242
        self.stdin = io.BytesIO() if kwargs.get("stdin") == subprocess.PIPE else None
        self.returncode: int | None = None
        self.terminated = self.killed = False
        self.stubborn = stubborn or undying
        self.undying = undying
        # Each real browser mints its own id; the first launch keeps the recorded one.
        guid = BROWSER_GUID if not FakeProcess.instances else f"{BROWSER_GUID[:-1]}{len(FakeProcess.instances)}"
        profile = profile_dir(self)
        port_file = f"{port}\n/devtools/browser/{guid}\n"
        if announce == "port-file":
            profile.mkdir(parents=True, exist_ok=True)
            (profile / LOCAL_DEVTOOLS_PORT_FILE).write_text(port_file)
        elif announce == "late":
            profile.mkdir(parents=True)
            threading.Timer(0.3, (profile / LOCAL_DEVTOOLS_PORT_FILE).write_text, args=(port_file,)).start()
        elif announce == "stderr":
            kwargs["stdout"].write(f"DevTools listening on ws://127.0.0.1:{port}/devtools/browser/{guid}\n".encode())
        elif kwargs["stdout"] != subprocess.DEVNULL:
            kwargs["stdout"].write(b"[FATAL] cannot open display\n")
        self.returncode = exit_code
        FakeProcess.instances.append(self)

    def poll(self) -> int | None:
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        if not self.stubborn:
            self.returncode = -15

    def kill(self) -> None:
        self.killed = True
        if not self.undying:
            self.returncode = -9

    def wait(self, timeout: float | None = None) -> int:
        if self.returncode is None:
            raise subprocess.TimeoutExpired("browser", timeout or 0)
        return self.returncode


def profile_dir(process: FakeProcess) -> Path:
    """The profile folder the browser was started with."""
    return Path(next(arg for arg in process.command if arg.startswith("--user-data-dir=")).split("=", 1)[1])


@pytest.fixture
def launch(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """Point the provider at a fake executable and a fake process; returns a setter for the process's behaviour.

    Profiles go under ``tmp_path`` rather than the system temp dir, and the
    fixture fails a test that leaves one behind.
    """
    executable = tmp_path / "chrome"
    executable.write_text("")
    executable.chmod(0o755)
    profiles = tmp_path / "profiles"
    profiles.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(profiles))
    monkeypatch.setenv(ENV_LOCAL_BROWSER_PATH, str(executable))
    monkeypatch.setattr(local, "LOCAL_BROWSER_STARTUP_TIMEOUT", 0.2)
    FakeProcess.instances = []
    behaviour: dict[str, Any] = {
        "announce": "port-file",
        "exit_code": None,
        "stubborn": False,
        "undying": False,
        "port": PORT,
    }

    def popen(command: list[str], **kwargs: Any) -> FakeProcess:
        return FakeProcess(command, **behaviour, **kwargs)

    monkeypatch.setattr(local.subprocess, "Popen", popen)
    yield behaviour
    leftovers = list(profiles.glob(f"{LOCAL_BROWSER_TEMP_PREFIX}*"))
    assert leftovers == [], f"a test left a profile behind: {leftovers}"


def eventually(condition: Any, within: float = 2.0) -> bool:
    deadline = time.monotonic() + within
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return bool(condition())


class SlowToStart(ThreadPoolExecutor):
    """Worker threads that pick up the first call, then wait for the test before running its first line."""

    def __init__(self) -> None:
        super().__init__(max_workers=2)
        self.picked_up, self.released, self._held = threading.Event(), threading.Event(), False

    def submit(self, fn: Any, /, *args: Any, **kwargs: Any) -> Any:
        if self._held:
            return super().submit(fn, *args, **kwargs)
        self._held = True

        def held() -> Any:
            self.picked_up.set()
            assert self.released.wait(5)
            return fn(*args, **kwargs)

        return super().submit(held)


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def installed_browser() -> str | None:
    try:
        return find_browser()
    except ConfigurationError:
        return None


needs_browser = pytest.mark.skipif(installed_browser() is None, reason="no Chromium-family browser is installed")


@pytest.fixture
def saved_profiles(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    if executable := installed_browser():
        monkeypatch.setenv(ENV_LOCAL_BROWSER_PATH, executable)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    return tmp_path / ".web-router-browser-profiles"
