"""What fetching the extension may cost: a bounded time."""

from __future__ import annotations

import threading
from pathlib import Path

import pytest

from tests.providers.captcha_download_helpers import Host, cache, host, solver
from tests.providers.captcha_extension_helpers import extension
from web_router.constants_captcha import EXTENSION_CACHE_WAIT, EXTENSION_DOWNLOAD_DEADLINE
from web_router.exceptions import ConfigurationError
from web_router.providers import _captcha_download
from web_router.providers._captcha_download import extension_source
from web_router.providers._captcha_extension import ResolvedSolver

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

    monkeypatch.setattr(_captcha_download, "wait", interrupted)
    with pytest.raises(KeyboardInterrupt):
        extension_source(solver)
    assert host.dropped.wait(1)


def test_a_process_waiting_on_a_download_outlasts_it() -> None:
    assert EXTENSION_DOWNLOAD_DEADLINE < EXTENSION_CACHE_WAIT
