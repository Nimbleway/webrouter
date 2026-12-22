"""A solver's pinned extension, downloaded once per user and kept.

The cache needs no record of its own: a finished folder is there under its final name, a held lock means a download
is running, and anything else is a download that stopped, which the next one clears away.
"""

from __future__ import annotations

import hashlib
import logging
import os
import shutil
import sys
import tempfile
import threading
import zipfile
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
    EXTENSION_CACHE_UNPACKED,
    EXTENSION_CACHE_WAIT,
    EXTENSION_DOWNLOAD_LIMIT,
    EXTENSION_DOWNLOAD_TIMEOUT,
    MSG_CAPTCHA_CACHE_NOT_OWN,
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
from web_router.providers._captcha_extension import ResolvedSolver, unpack
from web_router.providers._local_claim import claim_guard

_LOG = logging.getLogger(__name__)
_FLIGHTS: dict[Path, Future[Path]] = {}
_FLIGHTS_LOCK = threading.Lock()


def extension_source(solver: ResolvedSolver) -> Path:
    """The extension to copy: the caller's own, else the pinned release from this user's cache.

    Calls that find the cache empty together share one download, and its error if it fails.

    Raises:
        ConfigurationError: if the release cannot be downloaded, is not the one pinned, or was cached by another user.
    """
    if solver.source is not None:
        return solver.source
    extension = solver.extension
    folder = _cache() / f"{extension.name}-{extension.release.version}"
    if _finished(extension, folder):
        return folder
    with _FLIGHTS_LOCK:
        running = _FLIGHTS.get(folder)
        flight = running or _FLIGHTS.setdefault(folder, Future())
    if running is not None:
        return running.result()
    try:
        _fetch(extension, folder)
    except BaseException as exc:
        # An interrupt is this caller's own; the others are told the download failed.
        flight.set_exception(exc if isinstance(exc, Exception) else _failed(extension, MSG_CAPTCHA_DOWNLOAD_STOPPED))
        raise
    else:
        flight.set_result(folder)
        return folder
    finally:
        with _FLIGHTS_LOCK:
            del _FLIGHTS[folder]


def _cache() -> Path:
    env_var, default = EXTENSION_CACHE_ROOT_BY_PLATFORM.get(sys.platform, EXTENSION_CACHE_ROOT_DEFAULT)
    configured = os.environ.get(env_var, "") if env_var else ""
    root = configured if os.path.isabs(configured) else os.path.expanduser(default)
    return Path(root) / EXTENSION_CACHE_DIR


def _finished(extension: SolverExtension, folder: Path) -> bool:
    """Whether an earlier download is there to use.

    Raises:
        ConfigurationError: if another user put it there, since the cache's root can be a shared folder and what is
            in it is handed the caller's key.
    """
    if not folder.is_dir():
        return False
    # Root counts as this user: a container image can hold a folder root downloaded while building it.
    if sys.platform != "win32" and folder.lstat().st_uid not in (0, os.getuid()):
        raise _failed(extension, MSG_CAPTCHA_CACHE_NOT_OWN.format(path=folder))
    return True


def _fetch(extension: SolverExtension, folder: Path) -> None:
    """Fill ``folder``, unless another process does so first."""
    cache = folder.parent
    try:
        cache.mkdir(mode=0o700, parents=True, exist_ok=True)
        with claim_guard(cache / EXTENSION_CACHE_LOCK, EXTENSION_CACHE_WAIT):
            if _finished(extension, folder):
                return
            for stopped in cache.glob(f"{EXTENSION_CACHE_TEMP_PREFIX}*"):
                shutil.rmtree(stopped, ignore_errors=True)
            work = Path(tempfile.mkdtemp(prefix=EXTENSION_CACHE_TEMP_PREFIX, dir=cache))
            try:
                archive, unpacked = work / EXTENSION_CACHE_ARCHIVE, work / EXTENSION_CACHE_UNPACKED
                _LOG.info(MSG_CAPTCHA_DOWNLOADING, extension.label, extension.release.version, extension.release.url)
                _download(extension, archive)
                unpack(archive, unpacked, extension)
                unpacked.rename(folder)
            finally:
                shutil.rmtree(work, ignore_errors=True)
    except TimeoutError as exc:
        raise _failed(extension, MSG_CAPTCHA_DOWNLOAD_WAIT.format(timeout=EXTENSION_CACHE_WAIT)) from exc
    except (httpx.HTTPError, zipfile.BadZipFile, OSError, ImportError, ValueError) as exc:
        # The last two are a proxy in the environment that httpx cannot use.
        raise _failed(extension, describe(exc)) from exc


def _download(extension: SolverExtension, archive: Path) -> None:
    release: ExtensionRelease = extension.release
    digest, size = hashlib.sha256(), 0
    # Redirects are followed because the release host sends one, and no credential goes along.
    with (
        httpx.stream("GET", release.url, follow_redirects=True, timeout=EXTENSION_DOWNLOAD_TIMEOUT) as response,
        archive.open("wb") as file,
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
