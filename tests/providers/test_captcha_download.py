"""The pinned extension: fetched once, checked, and shared by every call and process that needs it.

A server on this machine stands in for the release host.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

import httpx
import pytest

from tests.providers.captcha_download_helpers import ARCHIVE, PARTIAL, Host, cache, host, solver
from tests.providers.captcha_extension_helpers import CAPSOLVER, extension
from web_router._environment import environment
from web_router.exceptions import ConfigurationError
from web_router.providers import _captcha_download
from web_router.providers._captcha_download import extension_source
from web_router.providers._captcha_extension import ResolvedSolver
from web_router.providers._local_claim import claim_guard

__all__ = ["cache", "extension", "host", "solver"]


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
    reason = "not the release" if change == "other-bytes" else "too large"
    with environment(False), pytest.raises(ConfigurationError, match=reason) as raised:
        extension_source(solver)
    assert "use_environment=False" in str(raised.value), "the variable it names is not read here"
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


@pytest.mark.parametrize("error", [ImportError("proxy-password"), ValueError("proxy-password")])
def test_a_proxy_httpx_cannot_use_is_a_configuration_error(
    error: Exception, solver: ResolvedSolver, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(*args: object, **options: object) -> None:
        raise error

    monkeypatch.setattr(httpx, "Client", refuse)
    with pytest.raises(ConfigurationError, match="proxy set for this process cannot be used") as raised:
        extension_source(solver)
    assert "proxy-password" not in "".join(traceback.format_exception(raised.value))


def test_a_defect_in_the_download_is_not_blamed_on_the_proxy(
    solver: ResolvedSolver, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def defect(*args: object) -> bool:
        raise ValueError("defect")

    monkeypatch.setattr(_captcha_download, "_pinned", defect)
    with pytest.raises(ValueError, match="defect"):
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
    assert "proxy-password" not in str(raised.value.__context__)
