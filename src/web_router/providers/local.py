"""Local provider: a Chromium-family browser launched on this machine.

A keyless subprocess with a loopback DevTools endpoint. Opening and closing
use the standard library. Viewport sizing uses CDP.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
import weakref
from collections import OrderedDict
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urlsplit

from pydantic import SecretStr

from web_router._environment import environment
from web_router.constants import (
    LOCAL_BROWSER_ENDED_MEMORY,
    LOCAL_BROWSER_KILL_TIMEOUT,
    LOCAL_BROWSER_LOG_FILE,
    LOCAL_BROWSER_LOG_TAIL,
    LOCAL_BROWSER_PROFILE_DIR,
    LOCAL_BROWSER_STARTUP_POLL,
    LOCAL_BROWSER_STARTUP_TIMEOUT,
    LOCAL_BROWSER_TEMP_PREFIX,
    LOCAL_BROWSER_TERMINATE_TIMEOUT,
    LOCAL_BROWSER_USER_DATA_ARG,
    LOCAL_CDP_URL,
    LOCAL_DEVTOOLS_LISTENING_PATTERN,
    LOCAL_DEVTOOLS_PORT_FILE,
    MSG_LOCAL_CLEANUP_FAILED,
    MSG_LOCAL_DID_NOT_START,
    MSG_LOCAL_EXITED,
    MSG_LOCAL_LOG_TAIL,
    MSG_LOCAL_STARTUP_TIMEOUT,
    MSG_LOCAL_UNKNOWN_SESSION,
    MSG_LOCAL_VIEWPORT_FAILED,
    PROVIDER_LOCAL,
)
from web_router.constants_local import (
    MSG_LOCAL_PROFILE_STOP_FAILED,
    MSG_LOCAL_PROFILE_UNLOCK_FAILED,
    MSG_LOCAL_PROFILE_VIEWPORT,
)
from web_router.exceptions import ProviderError
from web_router.providers._captcha_extension import ResolvedSolver, resolve_solver, stage_extension
from web_router.providers._local_captcha import check_key, confirm_loaded, solver_setting, with_extension
from web_router.providers._local_cdp import CdpConnection, CdpError, close_browser
from web_router.providers._local_find import find_browser as find_browser
from web_router.providers._local_find import find_chromium
from web_router.providers._local_lifeline import launch
from web_router.providers._local_profile import SavedProfile, saved_profile_name
from web_router.providers._local_switches import browser_arguments
from web_router.providers._local_temp_profile import remove_profile, warn_if_left
from web_router.providers.base import BrowserProvider
from web_router.types import BrowserRequest, BrowserSession, BrowserState, Viewport
from web_router.types_captcha import CaptchaSolver

_LISTENING = re.compile(LOCAL_DEVTOOLS_LISTENING_PATTERN)
_LOG = logging.getLogger(__name__)


@dataclass
class Launched:
    process: subprocess.Popen[bytes]
    root: Path
    timer: threading.Timer | None = None
    saved: SavedProfile | None = None
    endpoint: tuple[int, str] | None = field(default=None, repr=False)
    cleanup_failed: bool = False


class LocalBrowserProvider(BrowserProvider):
    """Launches a Chromium-family browser on this machine and hands back its CDP endpoint.

    Each session runs in its own browser process. The default uses a temporary
    profile, deleted at release. Naming a profile with ``persist_profile=True``
    uses a WebRouter-managed directory exclusively until Chromium stops.
    The DevTools endpoint listens on ``127.0.0.1`` only.

    Discovery checks ``executable_path``, ``CHROME_PATH``, standard OS install
    locations, then Playwright's Chromium. An invalid explicit path raises.

    Maps ``headless`` -- on unless it is ``False`` -- ``timeout`` and
    ``viewport``, and pairs ``profile`` with ``persist_profile=True``.
    A timer releases the session when its lifetime runs out,
    after which it reports ``expired``, and like every backend with a lifetime
    it gets :data:`~web_router.constants.BROWSER_TIMEOUT` when none is
    set. ``viewport`` is applied once the browser listens, with CDP's
    ``Browser.setContentsSize``, which resizes the window around a page of
    exactly that size; ``--window-size`` could not do it, because it sizes the
    outer window and even headless Chrome draws its page inside a frame --
    800x600 renders an 800x513 page. A browser too old to have that command
    fails the open rather than handing back a page of another size. A stock
    local browser has no stealth or proxy.

    ``solve_captchas=True`` loads CapSolver's extension with the caller's own
    key, from ``captcha_solver`` or ``CAPSOLVER_API_KEY``. The key is checked
    first, and discovery then takes Chromium only: Google Chrome ignores the
    extension.

    ``provider_options`` become Chrome switches. True emits a bare switch;
    False or None emits nothing. Endpoint, profile and normalized-option
    switches are reserved, as are sizing switches beside ``viewport``.

    Async opens use a worker thread. Cancellation cannot stop that thread;
    recorded browsers are stopped by close(), at exit, or on POSIX by dying with this process.
    """

    name: ClassVar[str] = PROVIDER_LOCAL
    supported_parameters: ClassVar[frozenset[str]] = frozenset(
        {"headless", "timeout", "viewport", "profile", "persist_profile", "solve_captchas"}
    )

    def __init__(
        self,
        *,
        executable_path: str | None = None,
        captcha_solver: CaptchaSolver | Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.executable_path = executable_path
        self.captcha_solver = solver_setting(captcha_solver)
        self._sessions: dict[str, Launched] = {}
        self._ended: OrderedDict[str, BrowserState] = OrderedDict()
        self._lock = threading.Lock()
        # On Windows a browser outlives the process that started it, and on POSIX it is ended
        # gracefully this way rather than by its lifeline closing, so one left open is stopped at exit.
        self._finalizer = weakref.finalize(self, _stop_all, self._sessions, self._lock)

    def _open(self, request: BrowserRequest) -> BrowserSession:
        name = saved_profile_name(request.profile, request.persist_profile)
        solver = self._solver() if request.solve_captchas else None
        executable = find_chromium(self.executable_path) if solver else find_browser(self.executable_path)
        arguments = browser_arguments(request)
        saved = SavedProfile(name) if name is not None else None
        root = saved.path.parent if saved else Path(tempfile.mkdtemp(prefix=LOCAL_BROWSER_TEMP_PREFIX))
        profile = saved.path if saved else root / LOCAL_BROWSER_PROFILE_DIR
        try:
            extension = stage_extension(solver, root) if solver else None
            if extension:
                arguments = with_extension(arguments, extension)
            command = [executable, LOCAL_BROWSER_USER_DATA_ARG.format(path=profile), *arguments]
            if saved is not None:
                saved.track_browser(-1)
            process = launch(command, root, private=saved is not None)
        except BaseException:
            _discard(saved, root)
            raise
        launched = Launched(process, root, saved=saved)
        raw: dict[str, Any] = {}
        try:
            if saved is not None:
                saved.track_browser(process.pid)
            port, path = self._wait_for_devtools(launched, executable)
            launched.endpoint = (port, path) if saved else None
            if solver and extension:
                raw["captcha_solver"] = confirm_loaded(port, path, extension, solver, saved=saved is not None)
            if request.viewport is not None:
                _size_page(port, path, request.viewport, executable, private=saved is not None)
        except BaseException:
            self._failed_start(launched)
            raise

        session_id = uuid.uuid4().hex if saved else path.rsplit("/", 1)[-1]
        self._track(launched, session_id, request.timeout)
        return BrowserSession(
            provider=self.name,
            session_id=session_id,
            cdp_url=SecretStr(LOCAL_CDP_URL.format(port=port, path=path)),
            raw=None
            if saved
            else {"pid": process.pid, "executable": executable, "port": port, "user_data_dir": str(profile)} | raw,
        )

    def _solver(self) -> ResolvedSolver:
        with environment(self.reads_environment):
            solver = resolve_solver(self.captcha_solver)
            check_key(solver)
        return solver

    def _track(self, launched: Launched, session_id: str, timeout: float | None) -> None:
        if timeout is not None:
            launched.timer = threading.Timer(timeout, self._end_session, args=(session_id, "expired"))
            launched.timer.daemon = True
        with self._lock:
            self._sessions[session_id] = launched
        if launched.timer is not None:
            launched.timer.start()

    def _failed_start(self, launched: Launched) -> None:
        try:
            _warn_cleanup(launched, _end(launched))
        except Exception:
            with self._lock:
                self._sessions[uuid.uuid4().hex] = launched
            _LOG.warning(MSG_LOCAL_PROFILE_UNLOCK_FAILED)

    async def _aopen(self, request: BrowserRequest) -> BrowserSession:
        return await asyncio.to_thread(self._open, request)

    def _release(self, session_id: str) -> None:
        if self._end_session(session_id, "released"):
            return
        with self._lock:
            known = session_id in self._ended
        if not known:
            raise ProviderError(self.name, MSG_LOCAL_UNKNOWN_SESSION.format(session_id=session_id))

    async def _arelease(self, session_id: str) -> None:
        await asyncio.to_thread(self._release, session_id)

    def _fetch(self, session_id: str) -> BrowserState:
        with self._lock:
            ended = self._ended.get(session_id)
            launched = self._sessions.get(session_id)
        if ended is not None:
            return ended
        if launched is None:
            raise ProviderError(self.name, MSG_LOCAL_UNKNOWN_SESSION.format(session_id=session_id))
        if launched.cleanup_failed:
            raise ProviderError(PROVIDER_LOCAL, MSG_LOCAL_PROFILE_UNLOCK_FAILED)
        code = launched.process.poll()
        if code is None:
            return "running"
        # Ended without being released: closed by hand if it exited cleanly, crashed if not.
        return "released" if code == 0 else "failed"

    async def _afetch(self, session_id: str) -> BrowserState:
        return await asyncio.to_thread(self._fetch, session_id)

    def close(self) -> None:
        """Stop every browser this provider launched that is still open.

        One that will not stop does not keep the rest running: each is tried,
        and the failures are reported together afterwards.
        """
        with self._lock:
            open_ids = list(self._sessions)
        errors: list[Exception] = []
        for session_id in open_ids:
            try:
                self._end_session(session_id, "released")
            except Exception as exc:
                errors.append(exc)
        if errors:
            message = MSG_LOCAL_CLEANUP_FAILED.format(count=len(errors), errors="; ".join(map(str, errors)))
            raise ProviderError(self.name, message, original=errors[0]) from errors[0]

    async def aclose(self) -> None:
        """Async counterpart of :meth:`close`."""
        await asyncio.to_thread(self.close)

    def _end_session(self, session_id: str, state: BrowserState) -> bool:
        """Stop a session's browser and remember how it ended. False if it was not open."""
        with self._lock:
            launched = self._sessions.pop(session_id, None)
            if launched is None:
                return False
            self._ended[session_id] = state
            while len(self._ended) > LOCAL_BROWSER_ENDED_MEMORY:
                self._ended.popitem(last=False)
        try:
            leftover = _end(launched)
        except BaseException:
            # A browser that survived being killed is still running, and saying
            # otherwise would let release() report success over a live process.
            with self._lock:
                self._ended.pop(session_id, None)
                self._sessions[session_id] = launched
            raise
        if leftover is not None:
            # Warned, not raised: the process is stopped, so the session bills
            # and runs no more, and the base class would report it ended over a
            # raise anyway. Kept in the table, so the next release() or close()
            # -- or, at the latest, this process exiting -- tries the removal again.
            with self._lock:
                self._sessions[session_id] = launched
            _warn_cleanup(launched, leftover)
        return True

    def _wait_for_devtools(self, launched: Launched, executable: str) -> tuple[int, str]:
        deadline = time.monotonic() + LOCAL_BROWSER_STARTUP_TIMEOUT
        while True:
            found = self._endpoint(launched)
            if found is not None:
                return found
            code = launched.process.poll()
            if code is not None:
                raise self._did_not_start(executable, launched, MSG_LOCAL_EXITED.format(code=code))
            if time.monotonic() >= deadline:
                raise self._did_not_start(
                    executable, launched, MSG_LOCAL_STARTUP_TIMEOUT.format(timeout=LOCAL_BROWSER_STARTUP_TIMEOUT)
                )
            time.sleep(LOCAL_BROWSER_STARTUP_POLL)

    def _endpoint(self, launched: Launched) -> tuple[int, str] | None:
        """The DevTools port and path the browser reports once it listens, or ``None`` until it does."""
        found = _read_port_file(launched.root / LOCAL_BROWSER_PROFILE_DIR)
        if found is not None or launched.saved is not None:
            return found
        match = _LISTENING.search(log_text(launched.root))
        url = urlsplit(match.group(1)) if match else None
        return (url.port, url.path) if url and url.port is not None and url.path else None

    def _did_not_start(self, executable: str, launched: Launched, detail: str) -> ProviderError:
        tail = "" if launched.saved else log_text(launched.root)[-LOCAL_BROWSER_LOG_TAIL:].strip()
        if tail:
            detail = MSG_LOCAL_LOG_TAIL.format(detail=detail, tail=tail)
        return ProviderError(self.name, MSG_LOCAL_DID_NOT_START.format(path=executable, detail=detail))


def _discard(saved: SavedProfile | None, root: Path) -> None:
    """Give up a profile no browser was started on."""
    if saved is None:
        shutil.rmtree(root, ignore_errors=True)
        return
    try:
        saved.release()
    except OSError:
        _LOG.warning(MSG_LOCAL_PROFILE_UNLOCK_FAILED)


def _size_page(port: int, path: str, viewport: Viewport, executable: str, *, private: bool) -> None:
    """Resize the browser's window around a page of exactly ``viewport``, over its CDP endpoint."""
    try:
        with CdpConnection(port, path) as cdp:
            page = cdp.first_page()
            window = cdp.call("Browser.getWindowForTarget", {"targetId": page})["windowId"]
            cdp.call(
                "Browser.setContentsSize", {"windowId": window, "width": viewport.width, "height": viewport.height}
            )
    except (OSError, ValueError, KeyError, CdpError) as exc:
        if private:
            raise ProviderError(PROVIDER_LOCAL, MSG_LOCAL_PROFILE_VIEWPORT) from None
        detail = MSG_LOCAL_VIEWPORT_FAILED.format(
            path=executable, width=viewport.width, height=viewport.height, detail=exc
        )
        raise ProviderError(PROVIDER_LOCAL, detail, original=exc) from exc


def _read_port_file(profile: Path) -> tuple[int, str] | None:
    try:
        lines = (profile / LOCAL_DEVTOOLS_PORT_FILE).read_text().splitlines()
    except OSError:
        return None
    # The browser may be caught halfway through writing it; a later poll sees the whole file.
    if len(lines) < 2 or not lines[0].isdigit() or not lines[1].startswith("/"):
        return None
    return int(lines[0]), lines[1]


def log_text(root: Path) -> str:
    """The browser's own output so far, or nothing when there is none to read."""
    try:
        return (root / LOCAL_BROWSER_LOG_FILE).read_text(errors="replace")
    except OSError:
        return ""


def _end(launched: Launched) -> OSError | None:
    """Stop Chromium, then release saved storage or remove the temporary profile."""
    if launched.timer is not None:
        launched.timer.cancel()
    if launched.saved:
        try:
            _stop_saved(launched)
        finally:
            # Only after the graceful close, which flushes the profile: closed first, the browser exits on its own.
            if launched.process.stdin is not None:
                launched.process.stdin.close()
        launched.cleanup_failed = True
        try:
            launched.saved.release()
        except OSError:
            raise ProviderError(PROVIDER_LOCAL, MSG_LOCAL_PROFILE_UNLOCK_FAILED) from None
        launched.cleanup_failed = False
        return None
    try:
        _stop(launched.process)
    finally:
        if launched.process.stdin is not None:
            launched.process.stdin.close()
        leftover = remove_profile(launched.root)
    return leftover


def _warn_cleanup(launched: Launched, error: OSError | None) -> None:
    if error is None:
        return
    if launched.saved:
        _LOG.warning(MSG_LOCAL_PROFILE_UNLOCK_FAILED)
    else:
        warn_if_left(launched.root, error)


def _stop_saved(launched: Launched) -> None:
    process = launched.process
    close_browser(process, launched.endpoint)
    try:
        _stop(process)
    except (OSError, subprocess.TimeoutExpired):
        raise ProviderError(PROVIDER_LOCAL, MSG_LOCAL_PROFILE_STOP_FAILED) from None


def _stop(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=LOCAL_BROWSER_TERMINATE_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=LOCAL_BROWSER_KILL_TIMEOUT)


def _stop_all(sessions: dict[str, Launched], lock: threading.Lock) -> None:
    with lock:
        survivors = list(sessions.values())
        sessions.clear()
    for launched in survivors:
        # Runs at interpreter exit, where there is nobody to raise to: one
        # browser that will not stop must not leave the others running.
        with contextlib.suppress(Exception):
            _end(launched)
