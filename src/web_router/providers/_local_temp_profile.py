"""Removing the local browser's temporary profiles: at release, and in a sweep for those a killed process left."""

from __future__ import annotations

import contextlib
import errno
import json
import logging
import os
import shutil
import tempfile
import time
import uuid
import warnings
from pathlib import Path

from web_router.constants import LOCAL_BROWSER_PROFILE_DIR, LOCAL_BROWSER_TEMP_PREFIX, MSG_LOCAL_PROFILE_LEFT
from web_router.constants_local import (
    LOCAL_BOOT_ID_FILE,
    LOCAL_BROWSER_OWNER_FILE,
    LOCAL_PID_NAMESPACE_LINK,
    LOCAL_PROFILE_REMOVE_DELAY,
    LOCAL_PROFILE_REMOVE_RETRIES,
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
    # The browser's own folder first, and the owner record with the root last: a removal stopped partway by a
    # helper still writing then leaves a root the next launch's sweep can still recognize and remove.
    for path in (root / LOCAL_BROWSER_PROFILE_DIR, root):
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
    pending = root / f".{LOCAL_BROWSER_OWNER_FILE}-{uuid.uuid4().hex}"
    try:
        pending.write_text(json.dumps([os.getpid(), browser_pid, _pid_namespace()]), encoding="utf-8")
        pending.replace(root / LOCAL_BROWSER_OWNER_FILE)
    except OSError as exc:
        _LOG.warning(MSG_LOCAL_OWNER_NOT_RECORDED, root, exc)


def sweep_abandoned() -> None:
    """Remove the temporary profiles whose launching process and browser have both exited.

    A process that is killed runs none of its cleanup, so its profiles stay in the temp directory -- on tmpfs,
    in memory -- with the session's cookies in them. Each launch clears what earlier ones left.
    """
    with contextlib.suppress(OSError):
        for root in Path(tempfile.gettempdir()).glob(f"{LOCAL_BROWSER_TEMP_PREFIX}*"):
            if _abandoned(root):
                _remove_once(root)


def _abandoned(root: Path) -> bool:
    try:
        if root.is_symlink() or not root.is_dir():
            return False
        if os.name == "posix" and root.stat().st_uid != os.getuid():
            return False
        pids = json.loads((root / LOCAL_BROWSER_OWNER_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return False
    if not (isinstance(pids, list) and len(pids) == 3 and pids[2] == _pid_namespace()):
        return False
    owner, browser = pids[:2]
    if not all(type(pid) is int and pid > 0 for pid in (owner, browser)):
        return False
    return process_exited(owner) and process_exited(browser)


def _pid_namespace() -> str:
    # Each kernel numbers its initial namespace the same, so the boot id tells two machines sharing a folder apart.
    try:
        boot = Path(LOCAL_BOOT_ID_FILE).read_text(encoding="utf-8").strip()
        return f"{boot}/{os.readlink(LOCAL_PID_NAMESPACE_LINK)}"
    except OSError:
        return ""
