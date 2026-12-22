"""The pinned extension: fetched once, checked, and shared by every call and process that needs it.

A server on this machine stands in for the release host.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from tests.providers.captcha_extension_helpers import CAPSOLVER, KEY, extension, zipped
from web_router.exceptions import ConfigurationError
from web_router.providers import _captcha_download
from web_router.providers._captcha_download import extension_source
from web_router.providers._captcha_extension import ResolvedSolver
from web_router.providers._local_claim import claim_guard

__all__ = ["extension"]


class Host:
    """What the release host serves, and how often it was asked."""

    def __init__(self, body: bytes) -> None:
        self.body = body
        self.status = 200
        self.delay = 0.0
        self.requests = 0
        self.url = ""


@pytest.fixture
def host(extension: Path, tmp_path: Path) -> Iterator[Host]:
    served = Host(zipped(extension, tmp_path / "release.zip").read_bytes())

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/release.zip":
                self.send_response(302)
                self.send_header("Location", "/stored.zip")
                self.end_headers()
                return
            served.requests += 1
            time.sleep(served.delay)
            self.send_response(served.status)
            self.send_header("Content-Length", str(len(served.body)))
            self.end_headers()
            self.wfile.write(served.body)

        def log_message(self, format: str, *args: object) -> None:
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    served.url = f"http://127.0.0.1:{server.server_port}/release.zip"
    yield served
    server.shutdown()
    server.server_close()


@pytest.fixture(autouse=True)
def cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "cache" / "extensions"
    monkeypatch.setattr(_captcha_download, "_cache", lambda: folder)
    return folder


@pytest.fixture
def solver(host: Host) -> ResolvedSolver:
    release = replace(CAPSOLVER.release, url=host.url, sha256=hashlib.sha256(host.body).hexdigest())
    return ResolvedSolver(replace(CAPSOLVER, release=release), SecretStr(KEY), None)


def test_the_first_use_downloads_and_the_next_ones_do_not(
    solver: ResolvedSolver, host: Host, cache: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO", logger="web_router")
    folder = extension_source(solver)

    assert folder == cache / "capsolver-1.17.2"
    assert (folder / CAPSOLVER.config_file).is_file()
    assert extension_source(solver) == folder
    assert host.requests == 1
    assert caplog.text.count(host.url) == 1
    assert sorted(path.name for path in cache.iterdir()) == [".lock", "capsolver-1.17.2"]


def test_the_callers_own_copy_downloads_nothing(solver: ResolvedSolver, host: Host, tmp_path: Path) -> None:
    assert extension_source(replace(solver, source=tmp_path)) == tmp_path
    assert host.requests == 0


@pytest.mark.skipif(sys.platform == "win32" or os.getuid() == 0, reason="needs an owner that is not root")
def test_a_folder_another_user_left_is_not_used(
    solver: ResolvedSolver, host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = extension_source(solver)
    monkeypatch.setattr(os, "getuid", lambda: folder.stat().st_uid + 1)
    with pytest.raises(ConfigurationError, match="belongs to another user"):
        extension_source(solver)
    assert host.requests == 1


def test_calls_at_the_same_time_share_one_download(solver: ResolvedSolver, host: Host) -> None:
    host.delay = 0.3
    with ThreadPoolExecutor(20) as pool:
        folders = set(pool.map(lambda _: extension_source(solver), range(20)))
    assert len(folders) == 1 and host.requests == 1


def test_calls_at_the_same_time_share_its_error_and_the_next_call_tries_again(
    solver: ResolvedSolver, host: Host
) -> None:
    host.delay, host.status = 0.3, 503
    together = threading.Barrier(5)

    def attempt(_: int) -> str:
        together.wait()
        with pytest.raises(ConfigurationError) as raised:
            extension_source(solver)
        return str(raised.value)

    with ThreadPoolExecutor(5) as pool:
        messages = set(pool.map(attempt, range(5)))
    assert len(messages) == 1 and CAPSOLVER.env_path in messages.pop()
    assert host.requests == 1

    host.status = 200
    assert extension_source(solver).is_dir()


@pytest.mark.parametrize("change", ["other-bytes", "too-large"])
def test_a_file_that_is_not_the_pinned_one_is_refused(
    change: str, solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    if change == "other-bytes":
        host.body += b"x"
    else:
        monkeypatch.setattr(_captcha_download, "EXTENSION_DOWNLOAD_LIMIT", 10)
    with pytest.raises(ConfigurationError, match="not the release" if change == "other-bytes" else "too large"):
        extension_source(solver)
    assert [path.name for path in cache.iterdir()] == [".lock"]


def test_a_download_that_stopped_halfway_is_cleared_and_never_used(solver: ResolvedSolver, cache: Path) -> None:
    stopped = cache / ".incomplete-abc"
    (stopped / "unpacked").mkdir(parents=True)
    assert (extension_source(solver) / "manifest.json").is_file()
    assert not stopped.exists()


def test_an_interrupted_download_fails_the_calls_waiting_on_it(
    solver: ResolvedSolver, monkeypatch: pytest.MonkeyPatch
) -> None:
    started, waiting = threading.Event(), threading.Event()

    def interrupted(*_: object) -> None:
        started.set()
        waiting.wait(5)
        time.sleep(0.1)
        raise KeyboardInterrupt

    monkeypatch.setattr(_captcha_download, "_fetch", interrupted)

    def waiter() -> None:
        started.wait(5)
        waiting.set()
        extension_source(solver)

    with ThreadPoolExecutor(1) as pool:
        waited = pool.submit(waiter)
        with pytest.raises(KeyboardInterrupt):
            extension_source(solver)
        with pytest.raises(ConfigurationError, match="interrupted"):
            waited.result(5)


HOLD = """
import sys, time
from pathlib import Path
from web_router.providers._local_claim import claim_guard
with claim_guard(Path(sys.argv[1])):
    print("held", flush=True)
    time.sleep(float(sys.argv[2]))
"""


def _holder(lock: Path, seconds: float) -> subprocess.Popen[str]:
    lock.parent.mkdir(parents=True, exist_ok=True)
    process = subprocess.Popen([sys.executable, "-c", HOLD, str(lock), str(seconds)], stdout=subprocess.PIPE, text=True)
    assert process.stdout is not None and process.stdout.readline() == "held\n"
    return process


def test_another_process_that_never_finishes_is_not_waited_on_for_ever(
    solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_captcha_download, "EXTENSION_CACHE_WAIT", 0.3)
    holder = _holder(cache / ".lock", 30)
    try:
        with pytest.raises(ConfigurationError, match="another process"):
            extension_source(solver)
    finally:
        holder.kill()
        holder.communicate()
    assert host.requests == 0
    assert extension_source(solver).is_dir(), "the system lets go of a killed process's lock"


def test_a_download_another_process_finished_is_used(solver: ResolvedSolver, host: Host, cache: Path) -> None:
    holder = _holder(cache / ".lock", 0.5)
    folder = cache / "capsolver-1.17.2"
    with ThreadPoolExecutor(1) as pool:
        waiting = pool.submit(extension_source, solver)
        time.sleep(0.2)
        assert not waiting.done()
        folder.mkdir()
        assert waiting.result(10) == folder
    holder.communicate()
    assert host.requests == 0


def test_a_free_lock_is_taken_without_waiting(tmp_path: Path) -> None:
    with claim_guard(tmp_path / "lock", 0.0):
        pass
    with claim_guard(tmp_path / "lock", 0.0):
        pass


@pytest.mark.parametrize("error", [ImportError("socksio"), ValueError("Unknown scheme for proxy URL")])
def test_a_proxy_httpx_cannot_use_is_a_configuration_error(
    error: Exception, solver: ResolvedSolver, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: object, **options: object) -> None:
        raise error

    monkeypatch.setattr(httpx, "stream", refuse)
    with pytest.raises(ConfigurationError):
        extension_source(solver)


def test_a_proxys_password_stays_out_of_the_error(
    solver: ResolvedSolver, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ALL_PROXY", "unknown://user:proxy-password@127.0.0.1:1")
    with pytest.raises(ConfigurationError) as raised:
        extension_source(solver)
    assert "proxy-password" not in str(raised.value)
