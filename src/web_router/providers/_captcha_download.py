"""A solver's pinned extension, downloaded once per user and kept.

What is cached is the release's own archive. Each use reads it once, checks those bytes against the pinned hash and
unpacks the same bytes, because the copy runs on the caller's pages and has solves paid for: nothing that happens to the
file afterwards can change what runs. A held lock means a download is running, which stays in memory until its hash
matches and is only then written.
"""

from __future__ import annotations

import hashlib
import logging
import os
import stat
import sys
import threading
from concurrent.futures import Future
from pathlib import Path

import httpx

from web_router._environment import env_value
from web_router.constants_captcha import (
    CAPTCHA_SOLVER_OPTION,
    EXTENSION_CACHE_DIR,
    EXTENSION_CACHE_LOCK,
    EXTENSION_CACHE_PARTIAL,
    EXTENSION_CACHE_ROOT_BY_PLATFORM,
    EXTENSION_CACHE_ROOT_DEFAULT,
    EXTENSION_CACHE_WAIT,
    EXTENSION_DOWNLOAD_DEADLINE,
    EXTENSION_DOWNLOAD_LIMIT,
    EXTENSION_DOWNLOAD_TIMEOUT,
    MSG_CAPTCHA_CACHE_INVALID,
    MSG_CAPTCHA_CACHE_NO_HOME,
    MSG_CAPTCHA_CACHE_NOT_A_FILE,
    MSG_CAPTCHA_CACHE_NOT_OWN,
    MSG_CAPTCHA_CACHE_WRITABLE,
    MSG_CAPTCHA_DOWNLOAD_FAILED,
    MSG_CAPTCHA_DOWNLOAD_HASH,
    MSG_CAPTCHA_DOWNLOAD_PROXY,
    MSG_CAPTCHA_DOWNLOAD_SIZE,
    MSG_CAPTCHA_DOWNLOAD_SLOW,
    MSG_CAPTCHA_DOWNLOAD_STOPPED,
    MSG_CAPTCHA_DOWNLOAD_WAIT,
    MSG_CAPTCHA_DOWNLOADING,
    OWNER_ONLY,
    OWNER_ONLY_DIR,
    SolverExtension,
)
from web_router.exceptions import ConfigurationError, describe
from web_router.providers._captcha_extension import ResolvedSolver
from web_router.providers._local_claim import claim_guard
from web_router.providers._total_limit import within

_LOG = logging.getLogger(__name__)
_OTHERS = stat.S_IRWXG | stat.S_IRWXO
_OTHERS_WRITE = stat.S_IWGRP | stat.S_IWOTH
_FLIGHTS: dict[tuple[int, Path], Future[bytes]] = {}
"""The downloads under way, by process: a forked child copies this, but not the threads that would finish them."""
_FLIGHTS_LOCK = threading.Lock()


def extension_source(solver: ResolvedSolver) -> Path | bytes:
    """The extension to copy: the caller's own path, else the pinned release's archive, read and checked.

    Calls that find the cache empty together share one download, and its error if it fails.

    Raises:
        ConfigurationError: if the release cannot be downloaded, is not the one pinned, or was cached where another user
            could change it.
    """
    if solver.source is not None:
        return solver.source
    extension = solver.extension
    archive = _cache() / f"{extension.name}-{extension.release.version}.zip"
    if not archive.is_absolute():  # expanduser() leaves "~" in place when it finds no home.
        raise _failed(extension, MSG_CAPTCHA_CACHE_NO_HOME)
    cached = _cached(extension, archive)
    if cached is not None:
        return cached
    key = (os.getpid(), archive)
    with _FLIGHTS_LOCK:
        running = _FLIGHTS.get(key)
        flight = running or _FLIGHTS.setdefault(key, Future())
    if running is not None:
        return running.result()
    try:
        data = _fetch(extension, archive)
    except BaseException as exc:
        # An interrupt is this caller's own; the others are told the download failed.
        flight.set_exception(exc if isinstance(exc, Exception) else _failed(extension, MSG_CAPTCHA_DOWNLOAD_STOPPED))
        raise
    else:
        flight.set_result(data)
        return data
    finally:
        with _FLIGHTS_LOCK:
            del _FLIGHTS[key]


def _cache() -> Path:
    env_var, default = EXTENSION_CACHE_ROOT_BY_PLATFORM.get(sys.platform, EXTENSION_CACHE_ROOT_DEFAULT)
    configured = env_value(env_var) if env_var else ""
    root = configured if os.path.isabs(configured) else os.path.expanduser(default)
    return Path(root) / EXTENSION_CACHE_DIR


def _cached(extension: SolverExtension, archive: Path) -> bytes | None:
    """The pinned release from an earlier download, or None if the cache holds anything else.

    Raises:
        ConfigurationError: if another user owns the cache or can write to it, since its root can be a shared folder,
            or if the archive, an unfinished one or the lock is not a regular file.
    """
    try:
        _require_private(extension, archive.parent)
        partial = archive.with_suffix(EXTENSION_CACHE_PARTIAL)
        for entry in (archive, partial, archive.with_name(EXTENSION_CACHE_LOCK)):
            if entry.exists() and not entry.is_file():  # Opening a named pipe would wait for its other end.
                raise _failed(extension, MSG_CAPTCHA_CACHE_NOT_A_FILE.format(path=entry))
        with archive.open("rb") as file:
            private = _owner_only(os.fstat(file.fileno()))  # The file that is read, whatever its path leads to by now.
            data = file.read(EXTENSION_DOWNLOAD_LIMIT + 1)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise _failed(extension, describe(exc)) from exc
    return data if private and _pinned(extension, data) else None


def _require_private(extension: SolverExtension, cache: Path) -> None:
    """Refuse a folder another user controls, before anything in it is read or written.

    Root counts as this user, because a container image can hold what root downloaded while building it.
    """
    found = cache.stat()
    if found.st_uid not in (0, os.getuid()):
        raise _failed(extension, MSG_CAPTCHA_CACHE_NOT_OWN.format(path=cache))
    if found.st_mode & _OTHERS_WRITE:
        raise _failed(extension, MSG_CAPTCHA_CACHE_WRITABLE.format(path=cache))


def _owner_only(archive: os.stat_result) -> bool:
    """Whether the archive is closed to others, or root's, which others may read but not write."""
    if archive.st_uid == os.getuid():
        return not archive.st_mode & _OTHERS
    return archive.st_uid == 0 and not archive.st_mode & _OTHERS_WRITE


def _pinned(extension: SolverExtension, data: bytes) -> bool:
    return hashlib.sha256(data).hexdigest() == extension.release.sha256


def _fetch(extension: SolverExtension, archive: Path) -> bytes:
    """Download the release and keep it at ``archive``, unless another process does so first."""
    cache = archive.parent
    try:
        cache.mkdir(mode=OWNER_ONLY_DIR, parents=True, exist_ok=True)
        with claim_guard(cache / EXTENSION_CACHE_LOCK, EXTENSION_CACHE_WAIT):
            cached = _cached(extension, archive)
            if cached is not None:
                return cached
            if os.path.lexists(archive):
                _LOG.warning(MSG_CAPTCHA_CACHE_INVALID, extension.label, archive)
            _LOG.info(MSG_CAPTCHA_DOWNLOADING, extension.label, extension.release.version, extension.release.url)
            data = _download(extension)
            partial = archive.with_suffix(EXTENSION_CACHE_PARTIAL)
            partial.unlink(missing_ok=True)  # Left by a process killed while writing it.
            create = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            try:
                with open(os.open(partial, create, OWNER_ONLY), "wb") as file:
                    file.write(data)
                partial.replace(archive)
            finally:
                partial.unlink(missing_ok=True)
            return data
    except TimeoutError as exc:
        raise _failed(extension, MSG_CAPTCHA_DOWNLOAD_WAIT.format(timeout=EXTENSION_CACHE_WAIT)) from exc
    except (httpx.HTTPError, OSError) as exc:
        raise _failed(extension, describe(exc)) from exc


def _download(extension: SolverExtension) -> bytes:
    """The release, checked, or an error once ``EXTENSION_DOWNLOAD_DEADLINE`` has passed.

    One left behind writes no file, and stops at the first part of the body it receives after that, or when a read
    times out.
    """
    given_up = threading.Event()
    try:
        return within(EXTENSION_DOWNLOAD_DEADLINE, lambda: _receive(extension, given_up))
    except TimeoutError as exc:
        raise _too_slow(extension) from exc
    finally:
        given_up.set()


def _client(extension: SolverExtension) -> httpx.Client:
    try:
        # Redirects are followed because the release host sends one, and no credential goes along.
        return httpx.Client(follow_redirects=True, timeout=EXTENSION_DOWNLOAD_TIMEOUT)
    except (httpx.InvalidURL, ImportError, ValueError):
        pass  # Each is a proxy in the environment that httpx cannot use.
    # Outside the except: httpx's error can quote part of the proxy's password, which would ride along on __context__.
    raise _failed(extension, MSG_CAPTCHA_DOWNLOAD_PROXY)


def _receive(extension: SolverExtension, given_up: threading.Event) -> bytes:
    received = bytearray()
    with _client(extension) as client, client.stream("GET", extension.release.url) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            if given_up.is_set():
                raise _too_slow(extension)
            received += chunk
            if len(received) > EXTENSION_DOWNLOAD_LIMIT:
                raise _failed(extension, MSG_CAPTCHA_DOWNLOAD_SIZE)
    data = bytes(received)
    if not _pinned(extension, data):
        raise _failed(extension, MSG_CAPTCHA_DOWNLOAD_HASH)
    return data


def _too_slow(extension: SolverExtension) -> ConfigurationError:
    return _failed(extension, MSG_CAPTCHA_DOWNLOAD_SLOW.format(timeout=EXTENSION_DOWNLOAD_DEADLINE))


def _failed(extension: SolverExtension, reason: str) -> ConfigurationError:
    return ConfigurationError(
        MSG_CAPTCHA_DOWNLOAD_FAILED.format(
            label=extension.label,
            url=extension.release.url,
            reason=reason,
            env_var=extension.env_path,
            option=CAPTCHA_SOLVER_OPTION,
        )
    )
