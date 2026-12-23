"""A solver's pinned extension, downloaded once per user and kept.

What is cached is the release's own archive. Each use reads it once, checks those bytes against the pinned hash and
unpacks the same bytes, because the caller's key is written into the copy: nothing that happens to the file afterwards
can put the key into something else. A held lock means a download is running, which stays in memory until its hash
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

from web_router.constants_captcha import (
    EXTENSION_CACHE_DIR,
    EXTENSION_CACHE_LOCK,
    EXTENSION_CACHE_PARTIAL,
    EXTENSION_CACHE_ROOT_BY_PLATFORM,
    EXTENSION_CACHE_ROOT_DEFAULT,
    EXTENSION_CACHE_WAIT,
    EXTENSION_DOWNLOAD_LIMIT,
    EXTENSION_DOWNLOAD_TIMEOUT,
    MSG_CAPTCHA_CACHE_INVALID,
    MSG_CAPTCHA_CACHE_NOT_OWN,
    MSG_CAPTCHA_CACHE_WRITABLE,
    MSG_CAPTCHA_DOWNLOAD_FAILED,
    MSG_CAPTCHA_DOWNLOAD_HASH,
    MSG_CAPTCHA_DOWNLOAD_SIZE,
    MSG_CAPTCHA_DOWNLOAD_STOPPED,
    MSG_CAPTCHA_DOWNLOAD_WAIT,
    MSG_CAPTCHA_DOWNLOADING,
    SolverExtension,
)
from web_router.exceptions import ConfigurationError, describe
from web_router.providers._captcha_extension import ResolvedSolver
from web_router.providers._local_claim import claim_guard

_LOG = logging.getLogger(__name__)
_OTHERS = stat.S_IRWXG | stat.S_IRWXO
_OTHERS_WRITE = stat.S_IWGRP | stat.S_IWOTH
_FLIGHTS: dict[Path, Future[bytes]] = {}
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
    cached = _cached(extension, archive)
    if cached is not None:
        return cached
    with _FLIGHTS_LOCK:
        running = _FLIGHTS.get(archive)
        flight = running or _FLIGHTS.setdefault(archive, Future())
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
            del _FLIGHTS[archive]


def _cache() -> Path:
    env_var, default = EXTENSION_CACHE_ROOT_BY_PLATFORM.get(sys.platform, EXTENSION_CACHE_ROOT_DEFAULT)
    configured = os.environ.get(env_var, "") if env_var else ""
    root = configured if os.path.isabs(configured) else os.path.expanduser(default)
    return Path(root) / EXTENSION_CACHE_DIR


def _cached(extension: SolverExtension, archive: Path) -> bytes | None:
    """The pinned release from an earlier download, or None if the cache holds anything else.

    Raises:
        ConfigurationError: if another user owns it or can change it, since the cache's root can be a shared folder.
    """
    try:
        folder = archive.parent.stat()
        with archive.open("rb") as file:
            entry = os.fstat(file.fileno())  # Of the file that is read, whatever its path leads to by now.
            data = file.read(EXTENSION_DOWNLOAD_LIMIT + 1)
        if sys.platform != "win32":
            _refuse_shared(extension, archive.parent, folder)
            _refuse_shared(extension, archive, entry)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise _failed(extension, describe(exc)) from exc
    return None if _open_to_others(entry) or not _pinned(extension, data) else data


def _refuse_shared(extension: SolverExtension, path: Path, found: os.stat_result) -> None:
    """Refuse what another user controls, and close this user's own folder to everyone else.

    Root counts as this user, because a container image can hold what root downloaded while building it. Others may
    then read it but not write to it.
    """
    if found.st_uid not in (0, os.getuid()):
        raise _failed(extension, MSG_CAPTCHA_CACHE_NOT_OWN.format(path=path))
    if found.st_uid != os.getuid():
        if found.st_mode & _OTHERS_WRITE:
            raise _failed(extension, MSG_CAPTCHA_CACHE_WRITABLE.format(path=path))
    elif stat.S_ISDIR(found.st_mode) and found.st_mode & _OTHERS:
        path.chmod(0o700)


def _open_to_others(entry: os.stat_result) -> bool:
    """Whether this user's own archive is open to others, who may have changed it or hold it open still."""
    return sys.platform != "win32" and entry.st_uid == os.getuid() and bool(entry.st_mode & _OTHERS)


def _pinned(extension: SolverExtension, data: bytes) -> bool:
    return hashlib.sha256(data).hexdigest() == extension.release.sha256


def _fetch(extension: SolverExtension, archive: Path) -> bytes:
    """Download the release and keep it at ``archive``, unless another process does so first."""
    cache = archive.parent
    try:
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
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
            with open(os.open(partial, create, 0o600), "wb") as file:
                file.write(data)
            partial.replace(archive)
            return data
    except TimeoutError as exc:
        raise _failed(extension, MSG_CAPTCHA_DOWNLOAD_WAIT.format(timeout=EXTENSION_CACHE_WAIT)) from exc
    except (httpx.HTTPError, OSError, ImportError, ValueError) as exc:
        # The last two are a proxy in the environment that httpx cannot use.
        raise _failed(extension, describe(exc)) from exc


def _download(extension: SolverExtension) -> bytes:
    received = bytearray()
    # Redirects are followed because the release host sends one, and no credential goes along.
    with httpx.stream(
        "GET", extension.release.url, follow_redirects=True, timeout=EXTENSION_DOWNLOAD_TIMEOUT
    ) as response:
        response.raise_for_status()
        for chunk in response.iter_bytes():
            received += chunk
            if len(received) > EXTENSION_DOWNLOAD_LIMIT:
                raise _failed(extension, MSG_CAPTCHA_DOWNLOAD_SIZE)
    data = bytes(received)
    if not _pinned(extension, data):
        raise _failed(extension, MSG_CAPTCHA_DOWNLOAD_HASH)
    return data


def _failed(extension: SolverExtension, reason: str) -> ConfigurationError:
    return ConfigurationError(
        MSG_CAPTCHA_DOWNLOAD_FAILED.format(
            label=extension.label, url=extension.release.url, reason=reason, env_var=extension.env_path
        )
    )
