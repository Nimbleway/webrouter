"""What fetching the extension may cost: a bounded time, a bounded read, and nothing at all for a refused key."""

from __future__ import annotations

import os
import threading
from concurrent.futures import Future
from pathlib import Path

import pytest

from tests.providers.captcha_download_helpers import Host, cache, host, solver
from tests.providers.captcha_extension_helpers import extension
from web_router.constants_captcha import EXTENSION_CACHE_WAIT, EXTENSION_DOWNLOAD_DEADLINE
from web_router.exceptions import ConfigurationError
from web_router.providers import _captcha_download, _captcha_extension, _local_captcha, _total_limit
from web_router.providers._captcha_download import extension_source
from web_router.providers._captcha_extension import ResolvedSolver
from web_router.types_captcha import CaptchaSolver

__all__ = ["cache", "extension", "host", "solver"]


@pytest.mark.parametrize("part", ["headers", "body"])
def test_a_host_that_sends_a_byte_at_a_time_is_given_up_on(
    part: str, solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.slow = part
    before = set(threading.enumerate())
    with monkeypatch.context() as patch:
        patch.setattr(_captcha_download, "EXTENSION_DOWNLOAD_DEADLINE", 0.2)
        with pytest.raises(ConfigurationError, match=r"it was not complete after 0\.2s"):
            extension_source(solver)
    assert all(thread.daemon for thread in set(threading.enumerate()) - before), "it would hold up the exit"
    assert [path.name for path in cache.iterdir()] == [".lock"]
    if part == "body":
        assert host.dropped.wait(1), "the download left behind went on"

    host.slow = ""
    assert extension_source(solver) == host.body


def test_an_interrupted_call_leaves_no_download_running(
    solver: ResolvedSolver, host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.slow = "body"

    def interrupted(*_: object) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(_total_limit, "wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        extension_source(solver)
    assert host.dropped.wait(1)


def test_a_download_that_ends_after_the_deadline_is_not_used(
    solver: ResolvedSolver, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def late(downloads: list[Future[bytes]], _: float) -> tuple[set[Future[bytes]], set[Future[bytes]]]:
        downloads[0].result(5)  # It ends between the wait running out and the caller looking.
        return set(), set(downloads)

    monkeypatch.setattr(_total_limit, "wait", late)
    with pytest.raises(ConfigurationError, match="it was not complete after"):
        extension_source(solver)
    assert [path.name for path in cache.iterdir()] == [".lock"]


def test_a_child_forked_during_a_download_does_its_own(solver: ResolvedSolver, monkeypatch: pytest.MonkeyPatch) -> None:
    """The child copies the list of downloads, but not the thread that would finish the one on it."""
    started, finish = threading.Event(), threading.Event()

    def parents(*_: object) -> bytes:
        started.set()
        finish.wait(10)
        return b"parent"

    monkeypatch.setattr(_captcha_download, "_fetch", parents)
    parent = threading.Thread(target=extension_source, args=(solver,))
    parent.start()
    assert started.wait(5)
    with monkeypatch.context() as child:
        child.setattr(os, "getpid", lambda: -1)
        child.setattr(_captcha_download, "_fetch", lambda *_: b"child")
        child.setattr(Future, "result", lambda *_: pytest.fail("the child waits for its parent's download"))
        assert extension_source(solver) == b"child"
    finish.set()
    parent.join(5)


def test_a_process_waiting_on_a_download_outlasts_it() -> None:
    assert EXTENSION_DOWNLOAD_DEADLINE < EXTENSION_CACHE_WAIT


def test_a_host_that_goes_silent_is_given_up_on_before_the_deadline(
    solver: ResolvedSolver, host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.delay = 1.0
    monkeypatch.setattr(_captcha_download, "EXTENSION_DOWNLOAD_TIMEOUT", 0.1)
    with pytest.raises(ConfigurationError, match="timed out"):
        extension_source(solver)


def test_a_cached_file_is_read_no_further_than_the_limit(
    solver: ResolvedSolver, host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    extension_source(solver)
    monkeypatch.setattr(_captcha_download, "EXTENSION_DOWNLOAD_LIMIT", 10)
    with pytest.raises(ConfigurationError, match="too large"):
        extension_source(solver)
    assert host.requests == 2


def test_a_refused_key_downloads_nothing(
    solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_: ResolvedSolver) -> None:
        raise ConfigurationError("refused")

    monkeypatch.setattr(_local_captcha, "resolve_solver", lambda setting: solver)
    monkeypatch.setattr(_local_captcha, "check_key", refuse)
    with pytest.raises(ConfigurationError, match="refused"):
        _local_captcha.ready_solver(None, True)
    assert host.requests == 0 and not cache.exists()


def test_a_missing_site_downloads_nothing(
    solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_captcha_extension, "SOLVER_EXTENSIONS", {"capsolver": solver.extension})
    monkeypatch.setattr(_local_captcha, "check_key", lambda _: None)
    with pytest.raises(ConfigurationError, match="CAPSOLVER_SITES"):
        _local_captcha.ready_solver(CaptchaSolver(api_key=solver.api_key), False)
    assert host.requests == 0 and not cache.exists()
