"""Local provider: a Chromium-family browser launched on this machine.

Browser only, and keyless -- the tier Jina Reader is for extract. Needs nothing
beyond the standard library: the browser is started as a subprocess with its
DevTools endpoint on a port it picks itself, sized over a bare CDP websocket
when a viewport is asked for, and ended by stopping the process.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import weakref
from collections import OrderedDict
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, ClassVar
from urllib.parse import urlsplit

from pydantic import SecretStr

from web_router.constants import (
    ENV_LOCAL_BROWSER_PATH,
    ENV_PLAYWRIGHT_BROWSERS_PATH,
    LOCAL_BROWSER_ARGS,
    LOCAL_BROWSER_ENDED_MEMORY,
    LOCAL_BROWSER_HEADLESS_ARG,
    LOCAL_BROWSER_KILL_TIMEOUT,
    LOCAL_BROWSER_LINUX_COMMANDS,
    LOCAL_BROWSER_LOG_FILE,
    LOCAL_BROWSER_LOG_TAIL,
    LOCAL_BROWSER_MAC_PATHS,
    LOCAL_BROWSER_PATH_OPTION,
    LOCAL_BROWSER_PROFILE_DIR,
    LOCAL_BROWSER_RESERVED_SWITCHES,
    LOCAL_BROWSER_START_URL,
    LOCAL_BROWSER_STARTUP_POLL,
    LOCAL_BROWSER_STARTUP_TIMEOUT,
    LOCAL_BROWSER_SWITCH_ARG,
    LOCAL_BROWSER_SWITCH_VALUE_ARG,
    LOCAL_BROWSER_TEMP_PREFIX,
    LOCAL_BROWSER_TERMINATE_TIMEOUT,
    LOCAL_BROWSER_USER_DATA_ARG,
    LOCAL_BROWSER_VIEWPORT_SWITCHES,
    LOCAL_BROWSER_WINDOWS_PATHS,
    LOCAL_BROWSER_WINDOWS_ROOTS,
    LOCAL_CDP_URL,
    LOCAL_DEVTOOLS_LISTENING_PATTERN,
    LOCAL_DEVTOOLS_PORT_FILE,
    MSG_LOCAL_BAD_PATH,
    MSG_LOCAL_CLEANUP_FAILED,
    MSG_LOCAL_DID_NOT_START,
    MSG_LOCAL_EXITED,
    MSG_LOCAL_LOG_TAIL,
    MSG_LOCAL_NO_BROWSER,
    MSG_LOCAL_RESERVED_SWITCH,
    MSG_LOCAL_STARTUP_TIMEOUT,
    MSG_LOCAL_UNKNOWN_SESSION,
    MSG_LOCAL_VIEWPORT_FAILED,
    MSG_LOCAL_VIEWPORT_SWITCH,
    PLAYWRIGHT_CACHE_BY_PLATFORM,
    PLAYWRIGHT_CHROMIUM_DIR_GLOB,
    PLAYWRIGHT_CHROMIUM_EXECUTABLES,
    PROVIDER_LOCAL,
)
from web_router.constants_local import (
    MSG_LOCAL_PROFILE_CLOSE_FALLBACK,
    MSG_LOCAL_PROFILE_STOP_FAILED,
    MSG_LOCAL_PROFILE_UNLOCK_FAILED,
)
from web_router.exceptions import ConfigurationError, ProviderError
from web_router.providers._local_cdp import CdpConnection, CdpError
from web_router.providers._local_profile import SavedProfile, remove_profile, saved_profile_name, warn_if_left
from web_router.providers.base import BrowserProvider
from web_router.types import BrowserRequest, BrowserSession, BrowserState, Viewport

_LISTENING = re.compile(LOCAL_DEVTOOLS_LISTENING_PATTERN)
_LOG = logging.getLogger(__name__)


@dataclass
class _Launched:
    process: subprocess.Popen[bytes]
    root: Path
    timer: threading.Timer | None = None
    saved: SavedProfile | None = None
    endpoint: tuple[int, str] | None = field(default=None, repr=False)


class LocalBrowserProvider(BrowserProvider):
    """Launches a Chromium-family browser on this machine and hands back its CDP endpoint.

    Each session runs in its own browser process. The default uses a temporary
    profile, deleted at release. Naming a profile with ``persist_profile=True``
    uses a WebRouter-managed directory exclusively until Chromium stops.
    The DevTools endpoint listens on ``127.0.0.1`` only.

    The browser is found in this order: ``executable_path`` from
    ``provider_config``, then the ``CHROME_PATH`` environment variable, then the
    usual install locations for Google Chrome and Chromium on this OS, then the
    Chromium ``playwright install chromium`` downloads. A path given explicitly
    that holds no executable raises rather than falling through, so a typo is
    not quietly answered by a different browser.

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
    local browser has no stealth, proxy or CAPTCHA solving.

    ``provider_options`` become command-line switches, untranslated:
    ``{"lang": "en-US"}`` is ``--lang=en-US``, ``True`` sends the bare switch
    and ``False`` or ``None`` sends nothing. The switches that locate the
    session, keep it on loopback or carry a normalized option are refused,
    however they are spelled, and so are the ones that size the window when
    ``viewport`` is set.

    :meth:`aopen` launches the browser on a worker thread so the event loop
    keeps running. Cancelling it cannot stop that thread: the browser it
    launches is still recorded here, and is stopped by :meth:`close` or, at the
    latest, when this process exits.
    """

    name: ClassVar[str] = PROVIDER_LOCAL
    supported_parameters: ClassVar[frozenset[str]] = frozenset(
        {"headless", "timeout", "viewport", "profile", "persist_profile"}
    )

    def __init__(self, *, executable_path: str | None = None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.executable_path = executable_path
        self._sessions: dict[str, _Launched] = {}
        self._ended: OrderedDict[str, BrowserState] = OrderedDict()
        self._lock = threading.Lock()
        # A browser outlives the Python process that started it, so one left
        # open is stopped at exit rather than lingering headless and unseen.
        self._finalizer = weakref.finalize(self, _stop_all, self._sessions, self._lock)

    def _open(self, request: BrowserRequest) -> BrowserSession:
        name = saved_profile_name(request.profile, request.persist_profile)
        executable = find_browser(self.executable_path)
        arguments = _arguments(request)
        saved = SavedProfile(name) if name is not None else None
        root = saved.path.parent if saved else Path(tempfile.mkdtemp(prefix=LOCAL_BROWSER_TEMP_PREFIX))
        profile = saved.path if saved else root / LOCAL_BROWSER_PROFILE_DIR
        command = [executable, LOCAL_BROWSER_USER_DATA_ARG.format(path=profile), *arguments]
        try:
            process = _launch(command, root, private=saved is not None)
        except BaseException:
            if saved:
                try:
                    saved.release()
                except OSError:
                    _LOG.warning(MSG_LOCAL_PROFILE_UNLOCK_FAILED)
            else:
                shutil.rmtree(root, ignore_errors=True)
            raise
        launched = _Launched(process, root, saved=saved)
        try:
            if saved is not None:
                saved.track_browser(process.pid)
            port, path = self._wait_for_devtools(launched, executable)
            launched.endpoint = (port, path) if saved else None
            if request.viewport is not None:
                _size_page(port, path, request.viewport, executable, private=saved is not None)
        except BaseException:
            _warn_cleanup(launched, _end(launched))
            raise

        session_id = uuid.uuid4().hex if saved else path.rsplit("/", 1)[-1]
        if request.timeout is not None:
            launched.timer = threading.Timer(request.timeout, self._end_session, args=(session_id, "expired"))
            launched.timer.daemon = True
        with self._lock:
            self._sessions[session_id] = launched
        if launched.timer is not None:
            launched.timer.start()
        return BrowserSession(
            provider=self.name,
            session_id=session_id,
            cdp_url=SecretStr(LOCAL_CDP_URL.format(port=port, path=path)),
            raw=None
            if saved
            else {"pid": process.pid, "executable": executable, "port": port, "user_data_dir": str(profile)},
        )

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

    def _wait_for_devtools(self, launched: _Launched, executable: str) -> tuple[int, str]:
        process, root = launched.process, launched.root
        deadline = time.monotonic() + LOCAL_BROWSER_STARTUP_TIMEOUT
        while True:
            found = _read_port_file(root / LOCAL_BROWSER_PROFILE_DIR)
            if found is None and launched.saved is None:
                found = _read_log(root)
            if found is not None:
                return found
            code = process.poll()
            if code is not None:
                raise self._did_not_start(executable, launched, MSG_LOCAL_EXITED.format(code=code))
            if time.monotonic() >= deadline:
                raise self._did_not_start(
                    executable, launched, MSG_LOCAL_STARTUP_TIMEOUT.format(timeout=LOCAL_BROWSER_STARTUP_TIMEOUT)
                )
            time.sleep(LOCAL_BROWSER_STARTUP_POLL)

    def _did_not_start(self, executable: str, launched: _Launched, detail: str) -> ProviderError:
        tail = "" if launched.saved else _log_text(launched.root)[-LOCAL_BROWSER_LOG_TAIL:].strip()
        if tail:
            detail = MSG_LOCAL_LOG_TAIL.format(detail=detail, tail=tail)
        return ProviderError(self.name, MSG_LOCAL_DID_NOT_START.format(path=executable, detail=detail))


def find_browser(explicit: str | None = None) -> str:
    """The Chromium-family executable the ``local`` provider would launch.

    Raises:
        ConfigurationError: if ``explicit`` or ``CHROME_PATH`` names no
            executable, or if none is installed where one is looked for.
    """
    configured = (
        (explicit, LOCAL_BROWSER_PATH_OPTION),
        (os.environ.get(ENV_LOCAL_BROWSER_PATH), ENV_LOCAL_BROWSER_PATH),
    )
    for value, source in configured:
        if value:
            found = shutil.which(os.path.expanduser(value))
            if found is None:
                raise ConfigurationError(MSG_LOCAL_BAD_PATH.format(path=value, source=source))
            return found
    for candidate in _candidates():
        found = shutil.which(candidate)
        if found is not None:
            return found
    raise ConfigurationError(
        MSG_LOCAL_NO_BROWSER.format(env_var=ENV_LOCAL_BROWSER_PATH, option=LOCAL_BROWSER_PATH_OPTION)
    )


def _candidates() -> Iterator[str]:
    yield from _INSTALLED.get(sys.platform, _nothing)()
    yield from _playwright_chromium()


def _mac() -> Iterator[str]:
    return (os.path.expanduser(path) for path in LOCAL_BROWSER_MAC_PATHS)


def _linux() -> Iterator[str]:
    return iter(LOCAL_BROWSER_LINUX_COMMANDS)


def _windows() -> Iterator[str]:
    for root in LOCAL_BROWSER_WINDOWS_ROOTS:
        base = os.environ.get(root)
        if base:
            yield from (str(Path(base, relative)) for relative in LOCAL_BROWSER_WINDOWS_PATHS)


def _nothing() -> Iterator[str]:
    return iter(())


_INSTALLED: dict[str, Callable[[], Iterator[str]]] = {"darwin": _mac, "linux": _linux, "win32": _windows}


def _playwright_chromium() -> Iterator[str]:
    cache = os.environ.get(ENV_PLAYWRIGHT_BROWSERS_PATH) or PLAYWRIGHT_CACHE_BY_PLATFORM.get(sys.platform)
    if not cache:
        return
    root = Path(os.path.expanduser(cache))
    if not root.is_dir():
        return
    # Newest revision first: an older one left behind by a previous install may no longer start.
    for revision in sorted(root.glob(PLAYWRIGHT_CHROMIUM_DIR_GLOB), key=_revision, reverse=True):
        yield from (str(revision / relative) for relative in PLAYWRIGHT_CHROMIUM_EXECUTABLES)


def _revision(directory: Path) -> int:
    number = directory.name.rpartition("-")[2]
    return int(number) if number.isdigit() else -1


def _arguments(request: BrowserRequest) -> list[str]:
    arguments = list(LOCAL_BROWSER_ARGS)
    if request.headless is not False:
        arguments.append(LOCAL_BROWSER_HEADLESS_ARG)
    if request.profile is not None and "profile-directory" in map(_switch_name, request.provider_options):
        raise ConfigurationError(MSG_LOCAL_RESERVED_SWITCH.format(names="profile-directory"))
    if request.viewport is not None:
        emitted = {_switch_name(key) for key, value in request.provider_options.items() if _emits(value)}
        sizing = sorted(emitted & LOCAL_BROWSER_VIEWPORT_SWITCHES)
        if sizing:
            raise ConfigurationError(MSG_LOCAL_VIEWPORT_SWITCH.format(names=", ".join(sizing)))
    arguments.extend(_switches(request.provider_options))
    arguments.append(LOCAL_BROWSER_START_URL)
    return arguments


def _switch_name(key: str) -> str:
    # Chrome reads `-x`, `--x` and `--x=1` alike, and matches case-insensitively on Windows.
    return key.lstrip("-").split("=", 1)[0].lower()


def _emits(value: Any) -> bool:
    # `False` and `None` switch an option off by leaving it out of the command.
    return value is not None and value is not False


def _switches(options: dict[str, Any]) -> list[str]:
    reserved = sorted({_switch_name(key) for key in options} & LOCAL_BROWSER_RESERVED_SWITCHES)
    if reserved:
        raise ConfigurationError(MSG_LOCAL_RESERVED_SWITCH.format(names=", ".join(reserved)))
    switches = []
    for key, value in options.items():
        if not _emits(value):
            continue
        template = LOCAL_BROWSER_SWITCH_ARG if value is True else LOCAL_BROWSER_SWITCH_VALUE_ARG
        switches.append(template.format(name=key.lstrip("-"), value=value))
    return switches


def _launch(command: list[str], root: Path, *, private: bool) -> subprocess.Popen[bytes]:
    if private:
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Output goes to a file rather than a pipe: a pipe nobody drains fills up
    # and stalls the browser, and the file is still there to quote on failure.
    with open(root / LOCAL_BROWSER_LOG_FILE, "wb") as log:
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)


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
            raise ProviderError(PROVIDER_LOCAL, "Could not set the local browser viewport.") from None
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


def _read_log(root: Path) -> tuple[int, str] | None:
    match = _LISTENING.search(_log_text(root))
    if match is None:
        return None
    url = urlsplit(match.group(1))
    return (url.port, url.path) if url.port is not None and url.path else None


def _log_text(root: Path) -> str:
    try:
        return (root / LOCAL_BROWSER_LOG_FILE).read_text(errors="replace")
    except OSError:
        return ""


def _end(launched: _Launched) -> OSError | None:
    """Stop Chromium, then release saved storage or remove the temporary profile."""
    if launched.timer is not None:
        launched.timer.cancel()
    if launched.saved:
        _stop_saved(launched)
        try:
            launched.saved.release()
        except OSError as exc:
            return exc
        return None
    try:
        _stop(launched.process)
    finally:
        leftover = remove_profile(launched.root)
    return leftover


def _warn_cleanup(launched: _Launched, error: OSError | None) -> None:
    if error is None:
        return
    if launched.saved:
        _LOG.warning(MSG_LOCAL_PROFILE_UNLOCK_FAILED)
    else:
        warn_if_left(launched.root, error)


def _stop_saved(launched: _Launched) -> None:
    process = launched.process
    if launched.endpoint is not None and process.poll() is None:
        try:
            with CdpConnection(*launched.endpoint) as cdp, contextlib.suppress(CdpError):
                cdp.call("Browser.close")
            process.wait(timeout=LOCAL_BROWSER_TERMINATE_TIMEOUT)
        except (OSError, ValueError, KeyError, CdpError, subprocess.TimeoutExpired):
            if process.poll() is None:
                _LOG.warning(MSG_LOCAL_PROFILE_CLOSE_FALLBACK)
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


def _stop_all(sessions: dict[str, _Launched], lock: threading.Lock) -> None:
    with lock:
        survivors = list(sessions.values())
        sessions.clear()
    for launched in survivors:
        # Runs at interpreter exit, where there is nobody to raise to: one
        # browser that will not stop must not leave the others running.
        with contextlib.suppress(Exception):
            _end(launched)
