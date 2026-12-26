"""Provider ``local``: closing while an open is still starting its browser.

An async open runs on a worker thread, which cancelling the call does not stop,
so ``close()`` can return before that thread has a session to show for it.
"""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from tests.providers.captcha_extension_helpers import (
    STAGED,
    extension,
    no_solver_environment,
    solver_devtools,
    solver_provider,
)
from tests.providers.local_browser_helpers import (
    BROWSER_GUID,
    PORT,
    FakeProcess,
    SlowToStart,
    eventually,
    gone,
    needs_browser,
    profile_dir,
)
from web_router.constants import LOCAL_DEVTOOLS_PORT_FILE
from web_router.exceptions import ProviderError
from web_router.providers import _local_captcha, local
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

__all__ = ["extension", "no_solver_environment"]

launch = local_browser_helpers.launch


@pytest.fixture
def silent_start(launch: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A browser that listens only once the test says so, which keeps its open in flight until then."""
    launch["announce"] = "nothing"
    monkeypatch.setattr(local, "LOCAL_BROWSER_STARTUP_TIMEOUT", 5.0)


def _start_listening(process: FakeProcess, port: int = PORT) -> None:
    profile_dir(process).mkdir(parents=True, exist_ok=True)
    (profile_dir(process) / LOCAL_DEVTOOLS_PORT_FILE).write_text(f"{port}\n/devtools/browser/{BROWSER_GUID}\n")


async def _cancel_once_launched(provider: LocalBrowserProvider, launched: Any) -> None:
    opening = asyncio.create_task(provider.aopen(BrowserRequest()))
    while not launched() and not opening.done():
        await asyncio.sleep(0.01)
    opening.cancel()
    with pytest.raises(asyncio.CancelledError):
        await opening


async def _open_threads_finished() -> None:
    await asyncio.get_running_loop().shutdown_default_executor()


async def test_an_open_cancelled_before_close_leaves_no_browser_behind(silent_start: None) -> None:
    provider = LocalBrowserProvider()
    await _cancel_once_launched(provider, lambda: FakeProcess.instances)
    (process,) = FakeProcess.instances

    await provider.aclose()
    assert process.returncode is None, "close() cannot see a browser whose open has not finished"
    _start_listening(process)
    await _open_threads_finished()

    assert process.terminated and process.returncode is not None
    assert not profile_dir(process).parent.exists()
    assert provider._sessions == {}


async def test_an_open_whose_thread_starts_only_after_the_close_stops_its_browser_too(launch: Any) -> None:
    pool = SlowToStart()
    asyncio.get_running_loop().set_default_executor(pool)
    provider = LocalBrowserProvider()
    opening = asyncio.create_task(provider.aopen(BrowserRequest()))
    while not pool.picked_up.is_set() and not opening.done():
        await asyncio.sleep(0.01)
    opening.cancel()
    await provider.aclose()
    pool.released.set()
    await _open_threads_finished()

    (process,) = FakeProcess.instances
    assert process.terminated and provider._sessions == {}


def test_an_open_that_close_overtakes_fails_and_stops_its_browser(silent_start: None) -> None:
    provider = LocalBrowserProvider()
    with ThreadPoolExecutor(max_workers=1) as pool:
        opening = pool.submit(provider.open, BrowserRequest())
        assert eventually(lambda: FakeProcess.instances)
        (process,) = FakeProcess.instances
        provider.close()
        _start_listening(process)
        with pytest.raises(ProviderError, match="closed while its browser was starting"):
            opening.result(timeout=5)

    assert process.terminated and process.returncode is not None
    assert not profile_dir(process).parent.exists()
    assert provider._sessions == {}


def test_a_close_before_the_browser_is_launched_overtakes_the_open_too(
    launch: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    reached, closed = threading.Event(), threading.Event()
    real_launch = local.launch

    def held(*args: Any, **kwargs: Any) -> Any:
        reached.set()
        assert closed.wait(5)
        return real_launch(*args, **kwargs)

    monkeypatch.setattr(local, "launch", held)
    provider = LocalBrowserProvider()
    with ThreadPoolExecutor(max_workers=1) as pool:
        opening = pool.submit(provider.open, BrowserRequest())
        assert reached.wait(5)
        provider.close()
        closed.set()
        with pytest.raises(ProviderError, match="closed while its browser was starting"):
            opening.result(timeout=5)

    (process,) = FakeProcess.instances
    assert process.terminated and provider._sessions == {}


@pytest.mark.usefixtures("no_solver_environment")
def test_a_solving_open_that_close_overtakes_hangs_up_its_key_connection(
    silent_start: None, extension: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_local_captcha, "check_key", lambda solver: None)
    devtools = solver_devtools(STAGED)
    provider = solver_provider(extension)
    with ThreadPoolExecutor(max_workers=1) as pool:
        opening = pool.submit(provider.open, BrowserRequest(solve_captchas=True))
        assert eventually(lambda: FakeProcess.instances)
        (process,) = FakeProcess.instances
        provider.close()
        _start_listening(process, devtools.port)
        with pytest.raises(ProviderError, match="closed while its browser was starting"):
            opening.result(timeout=5)

    assert "Fetch.enable" in devtools.sessions, "the open never got as far as swapping the key in"
    assert devtools.closed.wait(5), "the connection that swaps the key in is still open"
    assert not profile_dir(process).parent.exists()
    assert provider._sessions == {}


def test_a_closed_provider_opens_again(launch: Any) -> None:
    provider = LocalBrowserProvider()
    provider.close()
    with provider.open(BrowserRequest()) as browser:
        assert browser.status() == "running"
        assert list(provider._sessions) == [browser.session_id]


async def test_a_closed_provider_opens_again_from_async_code(launch: Any) -> None:
    provider = LocalBrowserProvider()
    await provider.aclose()
    async with await provider.aopen(BrowserRequest()) as browser:
        assert list(provider._sessions) == [browser.session_id]


@pytest.mark.browser
@needs_browser
async def test_a_real_open_cancelled_before_close_leaves_no_browser_behind(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[Any] = []
    real_launch = local.launch

    def spy(*args: Any, **kwargs: Any) -> Any:
        started.append(real_launch(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(local, "launch", spy)
    provider = LocalBrowserProvider()
    await _cancel_once_launched(provider, lambda: started)

    await provider.aclose()
    await _open_threads_finished()

    assert eventually(lambda: gone(started[0].pid), within=10)
    assert provider._sessions == {}
