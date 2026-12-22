"""A solver's pinned extension, downloaded once per user and kept.

What is cached is the release's own archive, which is checked against the pinned hash each time it is used, because
the caller's key is written into the copy made from it. A held lock means a download is running, and a temporary
folder without one is a download that stopped, which the next one clears away.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import stat
import sys
import tempfile
import threading
from concurrent.futures import Future
from pathlib import Path

import httpx

from web_router.constants_captcha import (
    EXTENSION_CACHE_ARCHIVE,
    EXTENSION_CACHE_DIR,
    EXTENSION_CACHE_LOCK,
    EXTENSION_CACHE_ROOT_BY_PLATFORM,
    EXTENSION_CACHE_ROOT_DEFAULT,
    EXTENSION_CACHE_TEMP_PREFIX,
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
    ExtensionRelease,
    SolverExtension,
)
from web_router.exceptions import ConfigurationError, describe
from web_router.providers._captcha_extension import ResolvedSolver
from web_router.providers._local_claim import claim_guard

_LOG = logging.getLogger(__name__)
_OTHERS = stat.S_IRWXG | stat.S_IRWXO
_OTHERS_WRITE = stat.S_IWGRP | stat.S_IWOTH
_FLIGHTS: dict[Path, Future[Path]] = {}
_FLIGHTS_LOCK = threading.Lock()


def extension_source(solver: ResolvedSolver) -> Path:
    """The extension to copy: the caller's own, else the pinned release from this user's cache.

    Calls that find the cache empty together share one download, and its error if it fails.

    Raises:
        ConfigurationError: if the release cannot be downloaded, is not the one pinned, or was cached where another user
            could change it.
    """
    if solver.source is not None:
        return solver.source
    extension = solver.extension
    archive = _cache() / f"{extension.name}-{extension.release.version}.zip"
    if _finished(extension, archive):
        return archive
    with _FLIGHTS_LOCK:
        running = _FLIGHTS.get(archive)
        flight = running or _FLIGHTS.setdefault(archive, Future())
    if running is not None:
        return running.result()
    try:
        _fetch(extension, archive)
    except BaseException as exc:
        # An interrupt is this caller's own; the others are told the download failed.
        flight.set_exception(exc if isinstance(exc, Exception) else _failed(extension, MSG_CAPTCHA_DOWNLOAD_STOPPED))
        raise
    else:
        flight.set_result(archive)
        return archive
    finally:
        with _FLIGHTS_LOCK:
            del _FLIGHTS[archive]


def _cache() -> Path:
    env_var, default = EXTENSION_CACHE_ROOT_BY_PLATFORM.get(sys.platform, EXTENSION_CACHE_ROOT_DEFAULT)
    configured = os.environ.get(env_var, "") if env_var else ""
    root = configured if os.path.isabs(configured) else os.path.expanduser(default)
    return Path(root) / EXTENSION_CACHE_DIR


def _finished(extension: SolverExtension, archive: Path) -> bool:
    """Whether an earlier download is there to use: private to this user, and still the pinned release.

    Raises:
        ConfigurationError: if another user owns it or can change it, since the cache's root can be a shared folder.
    """
    try:
        folder, entry = archive.parent.stat(), archive.lstat()
        if sys.platform != "win32":
            _refuse_shared(extension, archive.parent, folder)
            _refuse_shared(extension, archive, entry)
        if not stat.S_ISREG(entry.st_mode) or _open_to_others(entry):
            return False
        return _digest(archive) == extension.release.sha256
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise _failed(extension, describe(exc)) from exc


def _refuse_shared(extension: SolverExtension, path: Path, found: os.stat_result) -> None:
    """Refuse what another user controls, and close this user's own folder to everyone else.

    Root counts as this user, because a container image can hold what root downloaded while building it. Others may
    then read it but not write to it.
    """
    if found.st_uid not in (0, os.getuid()):
        raise _failed(extension, MSG_CAPTCHA_CACHE_NOT_OWN.format(path=path))
    if found.st_uid != os.getuid():
        if found.st_mode & _OTHERS_WRITE and not stat.S_ISLNK(found.st_mode):
            raise _failed(extension, MSG_CAPTCHA_CACHE_WRITABLE.format(path=path))
    elif stat.S_ISDIR(found.st_mode) and found.st_mode & _OTHERS:
        path.chmod(0o700)


def _open_to_others(entry: os.stat_result) -> bool:
    """Whether this user's own archive is open to others, who may have changed it or hold it open still."""
    return sys.platform != "win32" and entry.st_uid == os.getuid() and bool(entry.st_mode & _OTHERS)


def _digest(archive: Path) -> str:
    with archive.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _fetch(extension: SolverExtension, archive: Path) -> None:
    """Put the release at ``archive``, unless another process does so first."""
    cache = archive.parent
    try:
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        with claim_guard(cache / EXTENSION_CACHE_LOCK, EXTENSION_CACHE_WAIT):
            if _finished(extension, archive):
                return
            for stopped in cache.glob(f"{EXTENSION_CACHE_TEMP_PREFIX}*"):
                shutil.rmtree(stopped, ignore_errors=True)
            work = Path(tempfile.mkdtemp(prefix=EXTENSION_CACHE_TEMP_PREFIX, dir=cache))
            try:
                _LOG.info(MSG_CAPTCHA_DOWNLOADING, extension.label, extension.release.version, extension.release.url)
                _download(extension, work / EXTENSION_CACHE_ARCHIVE)
                _replace_invalid(extension, work, archive)
            finally:
                shutil.rmtree(work, ignore_errors=True)
    except TimeoutError as exc:
        raise _failed(extension, MSG_CAPTCHA_DOWNLOAD_WAIT.format(timeout=EXTENSION_CACHE_WAIT)) from exc
    except (httpx.HTTPError, OSError, ImportError, ValueError) as exc:
        # The last two are a proxy in the environment that httpx cannot use.
        raise _failed(extension, describe(exc)) from exc


def _replace_invalid(extension: SolverExtension, work: Path, archive: Path) -> None:
    """Move the download in ``work`` to ``archive``, over whatever :func:`_finished` would not use there."""
    if os.path.lexists(archive):
        _LOG.warning(MSG_CAPTCHA_CACHE_INVALID, extension.label, archive)
        if archive.is_dir() and not archive.is_symlink():
            archive.rename(work / archive.name)  # A file cannot replace a folder. It goes when ``work`` does.
    (work / EXTENSION_CACHE_ARCHIVE).replace(archive)


def _download(extension: SolverExtension, archive: Path) -> None:
    release: ExtensionRelease = extension.release
    digest, size = hashlib.sha256(), 0
    # Redirects are followed because the release host sends one, and no credential goes along.
    with (
        httpx.stream("GET", release.url, follow_redirects=True, timeout=EXTENSION_DOWNLOAD_TIMEOUT) as response,
        open(os.open(archive, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600), "wb") as file,
    ):
        response.raise_for_status()
        for chunk in response.iter_bytes():
            size += len(chunk)
            if size > EXTENSION_DOWNLOAD_LIMIT:
                raise _failed(extension, MSG_CAPTCHA_DOWNLOAD_SIZE)
            digest.update(chunk)
            file.write(chunk)
    if digest.hexdigest() != release.sha256:
        raise _failed(extension, MSG_CAPTCHA_DOWNLOAD_HASH)


def _failed(extension: SolverExtension, reason: str) -> ConfigurationError:
    return ConfigurationError(
        MSG_CAPTCHA_DOWNLOAD_FAILED.format(
            label=extension.label, url=extension.release.url, reason=reason, env_var=extension.env_path
        )
    )
