"""Removing the local browser's temporary profiles: at release, and in a sweep for those a killed process left."""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import sys
import tempfile
import time
import uuid
import warnings
from pathlib import Path

from web_router.constants import LOCAL_BROWSER_PROFILE_DIR, LOCAL_BROWSER_TEMP_PREFIX, MSG_LOCAL_PROFILE_LEFT
from web_router.constants_captcha import CAPTCHA_EXTENSIONS_DIR
from web_router.constants_local import (
    LOCAL_BOOT_ID_FILE,
    LOCAL_BROWSER_OWNER_FILE,
    LOCAL_PID_NAMESPACE_LINK,
    LOCAL_PROFILE_REMOVE_DELAY,
    LOCAL_PROFILE_REMOVE_RETRIES,
    MSG_LOCAL_EXTENSION_NOT_SWEPT,
    MSG_LOCAL_NO_PID_NAMESPACE,
    MSG_LOCAL_NOT_SWEPT,
    MSG_LOCAL_OWNER_NOT_RECORDED,
)
from web_router.providers._local_claim import process_exited

_LOG = logging.getLogger(__name__)


def remove_profile(root: Path) -> OSError | None:
    """Remove ``root``, and return why it could not be, or ``None`` once it is gone.

    A folder found not yet empty is tried again: a helper the browser started may still be writing to it.
    """
    for _ in range(LOCAL_PROFILE_REMOVE_RETRIES):
        error = _remove_once(root)
        if error is None or error.errno != errno.ENOTEMPTY:
            return error
        time.sleep(LOCAL_PROFILE_REMOVE_DELAY)
    return _remove_once(root)


def _remove_once(root: Path) -> OSError | None:
    # A solver's extension first, so a profile that cannot be removed does not keep it there too, and the
    # owner record with the root last: a removal stopped partway then leaves a root the next launch's sweep can still
    # recognize and remove.
    extensions = root / CAPTCHA_EXTENSIONS_DIR
    for path in (*([extensions] if extensions.exists() else []), root / LOCAL_BROWSER_PROFILE_DIR, root):
        try:
            shutil.rmtree(path)
        except FileNotFoundError:
            # Already gone -- by an earlier attempt that got partway, or by hand.
            continue
        except OSError as exc:
            return exc
    return None


def warn_if_left(root: Path, error: OSError | None) -> None:
    """Warn that ``root`` holds a stopped session's cookies and storage still, when ``error`` says it does."""
    if error is not None:
        warnings.warn(MSG_LOCAL_PROFILE_LEFT.format(path=root, error=error), RuntimeWarning, stacklevel=2)


def record_owner(root: Path, browser_pid: int) -> None:
    """Note in a temporary profile's root who launched its browser, so a later sweep can tell it was abandoned.

    Best effort: a root left without the note is never swept, which is the safe way to fail.
    """
    try:
        write_owner(root, browser_pid)
    except OSError as exc:
        _LOG.warning(MSG_LOCAL_OWNER_NOT_RECORDED, root, exc)


def write_owner(root: Path, browser_pid: int | None) -> None:
    """:func:`record_owner` for a root that must not be left without the note: it raises the ``OSError``.

    ``None`` is a browser about to start, whose PID is not known yet.
    """
    namespace = _pid_namespace()
    if namespace is None:
        raise OSError(MSG_LOCAL_NO_PID_NAMESPACE)
    pending = root / f".{LOCAL_BROWSER_OWNER_FILE}-{uuid.uuid4().hex}"
    pending.write_text(json.dumps([os.getpid(), browser_pid, namespace]), encoding="utf-8")
    pending.replace(root / LOCAL_BROWSER_OWNER_FILE)


def mark_starting(root: Path) -> None:
    """Note that a browser is about to start in ``root``, if it has an owner on record: only a solver's session does.

    The browser can outlive this process, always on Windows. Until its PID is on record, a sweep that finds this process
    gone removes the solver's extension and leaves the profile.
    """
    if (root / LOCAL_BROWSER_OWNER_FILE).exists():
        write_owner(root, None)


def sweep_abandoned() -> None:
    """Remove the temporary profiles whose launching process and browser have both exited.

    A process that is killed runs none of its cleanup, so its profiles stay in the temp directory -- on tmpfs,
    in memory -- with the session's cookies in them. Each launch clears what earlier ones left. From one killed as its
    browser started, which may still be running, only the solver's extension is removed.
    """
    for root in Path(tempfile.gettempdir()).glob(f"{LOCAL_BROWSER_TEMP_PREFIX}*"):
        pids = _recorded(root)
        if pids is None or not process_exited(pids[0]):
            continue
        if pids[1] is None:
            _sweep_extension(root / CAPTCHA_EXTENSIONS_DIR)
        elif process_exited(pids[1]) and (error := _remove_once(root)) is not None:
            _LOG.warning(MSG_LOCAL_NOT_SWEPT, root, error)


def _sweep_extension(extensions: Path) -> None:
    try:
        shutil.rmtree(extensions)
    except FileNotFoundError:
        return  # An earlier sweep's work.
    except OSError as exc:
        _LOG.warning(MSG_LOCAL_EXTENSION_NOT_SWEPT, extensions, exc)


def _recorded(root: Path) -> tuple[int, int | None] | None:
    """The owner's and the browser's PIDs, or ``None`` for a root this process cannot judge, which is left alone."""
    try:
        if root.is_symlink() or not root.is_dir():
            return None
        if os.name == "posix" and root.stat().st_uid != os.getuid():
            return None
        pids = json.loads((root / LOCAL_BROWSER_OWNER_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    namespace = _pid_namespace()
    if namespace is None or not (isinstance(pids, list) and len(pids) == 3 and pids[2] == namespace):
        return None
    owner, browser = pids[:2]
    if not _is_pid(owner) or not (browser is None or _is_pid(browser)):
        return None
    return owner, browser


def _is_pid(value: object) -> bool:
    return type(value) is int and 0 < value <= 2**31 - 1


def _pid_namespace() -> str | None:
    """Where PIDs are numbered: empty off Linux, which has one table, and ``None`` when Linux will not say."""
    if not sys.platform.startswith("linux"):
        return ""
    # Each kernel numbers its initial namespace the same, so the boot id tells two machines sharing a folder apart.
    try:
        boot = Path(LOCAL_BOOT_ID_FILE).read_text(encoding="utf-8").strip()
        return f"{boot}/{os.readlink(LOCAL_PID_NAMESPACE_LINK)}"
    except OSError:
        return None
