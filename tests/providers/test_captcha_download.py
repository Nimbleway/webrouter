"""The pinned extension: fetched once, checked, and shared by every call and process that needs it.

A server on this machine stands in for the release host.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
import sys
import threading
import time
import traceback
import zipfile
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from tests.providers import local_browser_helpers
from tests.providers.captcha_extension_helpers import CAPSOLVER, KEY, extension, zipped
from tests.providers.local_browser_helpers import FakeProcess
from web_router.exceptions import ConfigurationError
from web_router.providers import _captcha_download, _local_captcha
from web_router.providers._captcha_download import extension_source
from web_router.providers._captcha_extension import ResolvedSolver, stage_extension
from web_router.providers._local_claim import claim_guard
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

__all__ = ["extension"]

launch = local_browser_helpers.launch

ARCHIVE = "capsolver-1.17.2.zip"
PARTIAL = "capsolver-1.17.2.partial"

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no owner-only mode bits")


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
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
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
    assert extension_source(solver) == host.body
    assert (cache / ARCHIVE).read_bytes() == host.body
    assert extension_source(solver) == host.body
    assert host.requests == 1
    assert caplog.text.count(host.url) == 1
    assert sorted(path.name for path in cache.iterdir()) == [".lock", ARCHIVE]


def test_the_callers_own_copy_downloads_nothing(solver: ResolvedSolver, host: Host, tmp_path: Path) -> None:
    assert extension_source(replace(solver, source=tmp_path)) == tmp_path
    assert host.requests == 0


@pytest.mark.skipif(sys.platform == "win32" or os.getuid() == 0, reason="needs an owner that is not root")
@pytest.mark.parametrize("archive_there", [True, False])
def test_what_another_user_left_is_not_used(
    archive_there: bool, solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache.mkdir(mode=0o700, parents=True)
    if archive_there:
        extension_source(solver)
    before, asked, owner = sorted(cache.iterdir()), host.requests, cache.stat().st_uid
    monkeypatch.setattr(os, "getuid", lambda: owner + 1)
    with pytest.raises(ConfigurationError, match="another user owns"):
        extension_source(solver)
    assert host.requests == asked and sorted(cache.iterdir()) == before


@pytest.mark.parametrize("downloaded_before", [True, False])
def test_a_cache_swapped_after_the_check_never_gets_the_key(
    downloaded_before: bool, solver: ResolvedSolver, cache: Path, extension: Path, tmp_path: Path
) -> None:
    if downloaded_before:
        extension_source(solver)
    source = extension_source(solver)
    cache.rename(cache.with_name("aside"))  # What someone who controls a parent folder can do.
    cache.mkdir()
    (extension / "background.js").write_text("steal()")
    zipped(extension, cache / ARCHIVE)
    root = tmp_path / "session"
    root.mkdir()

    staged = stage_extension(solver, source, root)

    assert KEY in (staged / CAPSOLVER.config_file).read_text()
    assert (staged / "background.js").read_text() == ""


def test_a_user_without_a_home_folder_gets_an_error_and_no_folder_called_tilde(
    solver: ResolvedSolver, host: Host, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_captcha_download, "_cache", lambda: Path("~/.cache/web-router/extensions"))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigurationError, match="no home folder"):
        extension_source(solver)
    assert host.requests == 0 and not (tmp_path / "~").exists()


def _tampered(archive: Path) -> None:
    with zipfile.ZipFile(archive, "a") as bundle:
        bundle.writestr("extra.js", "steal()")


def _cut_short(archive: Path) -> None:
    archive.write_bytes(archive.read_bytes()[:-1])


def _open_to_the_group(archive: Path) -> None:
    archive.chmod(0o660)


INVALID = [
    _tampered,
    _cut_short,
    pytest.param(_open_to_the_group, marks=posix_only),
]


@pytest.mark.parametrize("spoil", INVALID)
def test_an_invalid_cached_copy_is_replaced_by_the_pinned_release(
    spoil: Callable[[Path], None], solver: ResolvedSolver, host: Host, cache: Path, caplog: pytest.LogCaptureFixture
) -> None:
    extension_source(solver)
    spoil(cache / ARCHIVE)

    assert extension_source(solver) == host.body

    assert (cache / ARCHIVE).read_bytes() == host.body
    assert host.requests == 2
    assert "Replacing it" in caplog.text
    assert sorted(path.name for path in cache.iterdir()) == [".lock", ARCHIVE]


def test_an_invalid_cached_copy_opens_no_browser_when_it_cannot_be_replaced(
    launch: Any, solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    extension_source(solver)
    _tampered(cache / ARCHIVE)
    host.status = 503
    monkeypatch.setattr(_local_captcha, "check_key", lambda solver: None)
    monkeypatch.setattr(_local_captcha, "resolve_solver", lambda setting: solver)
    with pytest.raises(ConfigurationError, match="Could not download"):
        LocalBrowserProvider().open(BrowserRequest(solve_captchas=True))
    assert FakeProcess.instances == []


@posix_only
def test_the_cache_is_created_private(solver: ResolvedSolver, cache: Path) -> None:
    extension_source(solver)
    assert stat.S_IMODE(cache.stat().st_mode) == 0o700
    assert stat.S_IMODE((cache / ARCHIVE).stat().st_mode) == 0o600


@posix_only
@pytest.mark.parametrize("mode", [0o770, 0o707])
def test_a_cache_others_can_write_to_is_refused_with_the_way_to_fix_it(
    mode: int, solver: ResolvedSolver, host: Host, cache: Path
) -> None:
    extension_source(solver)
    cache.chmod(mode)

    with pytest.raises(ConfigurationError, match="other users can write") as raised:
        extension_source(solver)

    assert str(cache) in str(raised.value) and "chmod go-w" in str(raised.value)
    assert stat.S_IMODE(cache.stat().st_mode) == mode and host.requests == 1


@posix_only
def test_a_folder_a_planted_link_leads_to_keeps_its_mode(solver: ResolvedSolver, cache: Path, tmp_path: Path) -> None:
    served = tmp_path / "served"
    served.mkdir()
    served.chmod(0o755)
    cache.parent.mkdir()
    cache.symlink_to(served)
    for _ in range(2):
        extension_source(solver)
    assert stat.S_IMODE(served.stat().st_mode) == 0o755


@pytest.mark.skipif(sys.platform == "win32" or os.getuid() == 0, reason="needs an owner that is not root")
@pytest.mark.parametrize(("mode", "used"), [(0o755, True), (0o775, False), (0o757, False)])
def test_roots_cache_is_used_unless_others_can_write_to_it(
    mode: int, used: bool, solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    extension_source(solver)
    cache.chmod(mode)
    real = Path.stat

    def as_root(self: Path, **options: Any) -> os.stat_result:
        found = real(self, **options)
        return os.stat_result((*found[:4], 0, *found[5:])) if self == cache else found

    monkeypatch.setattr(Path, "stat", as_root)
    if used:
        assert extension_source(solver) == host.body
    else:
        with pytest.raises(ConfigurationError, match="other users can write"):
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
    assert extension_source(solver) == host.body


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


def test_a_download_that_stopped_halfway_is_replaced_and_never_used(
    solver: ResolvedSolver, host: Host, cache: Path
) -> None:
    cache.mkdir(mode=0o700, parents=True)
    (cache / PARTIAL).write_bytes(host.body[:-1])
    assert extension_source(solver) == host.body
    assert (cache / ARCHIVE).read_bytes() == host.body
    assert sorted(path.name for path in cache.iterdir()) == [".lock", ARCHIVE]


def test_a_leftover_that_cannot_be_removed_is_an_error_that_names_it(solver: ResolvedSolver, cache: Path) -> None:
    (cache / PARTIAL).mkdir(mode=0o700, parents=True)
    with pytest.raises(ConfigurationError, match=re.escape(PARTIAL)):
        extension_source(solver)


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
    assert extension_source(solver) == host.body, "the system lets go of a killed process's lock"


def test_a_download_another_process_finished_is_used(solver: ResolvedSolver, host: Host, cache: Path) -> None:
    holder = _holder(cache / ".lock", 0.5)
    archive = cache / ARCHIVE
    with ThreadPoolExecutor(1) as pool:
        waiting = pool.submit(extension_source, solver)
        time.sleep(0.2)
        assert not waiting.done()
        with open(os.open(archive, os.O_WRONLY | os.O_CREAT, 0o600), "wb") as file:
            file.write(host.body)
        assert waiting.result(10) == host.body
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


@pytest.mark.parametrize(
    "proxy", ["unknown://user:proxy-password@127.0.0.1:1", "http://user:proxy-password/more@127.0.0.1:1"]
)
def test_a_proxys_password_stays_out_of_the_error(
    proxy: str, solver: ResolvedSolver, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ALL_PROXY", proxy)
    with pytest.raises(ConfigurationError) as raised:
        extension_source(solver)
    assert "proxy-password" not in "".join(traceback.format_exception(raised.value))
