"""Managing the local browser's saved and temporary profiles."""

from __future__ import annotations

import contextlib
import errno
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import time
import uuid
import warnings
from pathlib import Path

from web_router.constants import (
    LOCAL_BROWSER_PROFILE_DIR,
    LOCAL_BROWSER_TEMP_PREFIX,
    LOCAL_DEVTOOLS_PORT_FILE,
    MSG_LOCAL_PROFILE_LEFT,
)
from web_router.constants_local import (
    LOCAL_BOOT_ID_FILE,
    LOCAL_BROWSER_OWNER_FILE,
    LOCAL_PID_NAMESPACE_LINK,
    LOCAL_PROFILE_REMOVE_DELAY,
    LOCAL_PROFILE_REMOVE_RETRIES,
    LOCAL_SAVED_PROFILE_LOCK_DIR,
    LOCAL_SAVED_PROFILES_DIR,
    MSG_LOCAL_OWNER_NOT_RECORDED,
    MSG_LOCAL_PROFILE_DIRECTORY,
    MSG_LOCAL_PROFILE_IN_USE,
    MSG_LOCAL_PROFILE_NAME,
    MSG_LOCAL_PROFILE_OPT_IN,
    MSG_LOCAL_PROFILE_OWNER,
    MSG_LOCAL_PROFILE_PERMISSIONS,
    MSG_LOCAL_PROFILE_RECOVERY,
    MSG_LOCAL_PROFILE_STALE_ENDPOINT,
    MSG_LOCAL_PROFILE_STORAGE,
)
from web_router.exceptions import ConfigurationError
from web_router.providers._local_claim import claim_guard, process_exited

_LOG = logging.getLogger(__name__)
_PROFILE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_WINDOWS_RESERVED = {"con", "prn", "aux", "nul", *(f"{prefix}{n}" for prefix in ("com", "lpt") for n in range(10))}


def saved_profile_name(profile: str | None, persist: bool | None) -> str | None:
    if profile is None and persist is None:
        return None
    if profile is None or persist is not True:
        raise ConfigurationError(MSG_LOCAL_PROFILE_OPT_IN)
    if not valid_profile_name(profile):
        raise ConfigurationError(MSG_LOCAL_PROFILE_NAME)
    return profile


def valid_profile_name(name: object) -> bool:
    return isinstance(name, str) and bool(_PROFILE_NAME.fullmatch(name)) and name not in _WINDOWS_RESERVED


def _managed_directory(path: Path) -> None:
    if path.is_symlink() or path.resolve() != path.parent.resolve() / path.name:
        raise ConfigurationError(MSG_LOCAL_PROFILE_DIRECTORY)


class SavedProfile:
    def __init__(self, name: str) -> None:
        store = Path.home() / LOCAL_SAVED_PROFILES_DIR
        root = store / name
        self.path = root / LOCAL_BROWSER_PROFILE_DIR
        self.lock = root / LOCAL_SAVED_PROFILE_LOCK_DIR
        self._owner = self.lock / LOCAL_BROWSER_OWNER_FILE
        self._removed: Path | None = None
        try:
            for directory in (store, root, self.path):
                _managed_directory(directory)
            store.mkdir(mode=0o700, exist_ok=True)
            if os.name == "posix" and stat.S_IMODE(store.stat().st_mode) & 0o077:
                raise ConfigurationError(MSG_LOCAL_PROFILE_PERMISSIONS)
            root.mkdir(mode=0o700, exist_ok=True)
            guard = store / f".claim-{name}"
            _managed_directory(guard)
            with claim_guard(guard):
                self._acquire()
                try:
                    self.track_browser(0)
                except ConfigurationError:
                    with contextlib.suppress(OSError):
                        self._remove_claim()
                    raise
        except (OSError, RuntimeError):
            raise ConfigurationError(MSG_LOCAL_PROFILE_STORAGE) from None
        try:
            self._remove_endpoint()
        except OSError:
            with contextlib.suppress(OSError):
                self._remove_claim()
            raise ConfigurationError(MSG_LOCAL_PROFILE_STALE_ENDPOINT) from None

    def _acquire(self) -> None:
        try:
            self.lock.mkdir(mode=0o700)
        except FileExistsError:
            if not self._previous_processes_exited():
                raise ConfigurationError(MSG_LOCAL_PROFILE_RECOVERY) from None
            self._remove_claim()
            self.lock.mkdir(mode=0o700)

    def _previous_processes_exited(self) -> bool:
        if self.lock.is_symlink() or self._owner.is_symlink():
            return False
        try:
            pids = json.loads(self._owner.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            return False
        if not (isinstance(pids, list) and len(pids) == 2 and type(pids[0]) is int and 0 < pids[0] <= 2**31 - 1):
            return False
        if not process_exited(pids[0]):
            raise ConfigurationError(MSG_LOCAL_PROFILE_IN_USE)
        return type(pids[1]) is int and 0 <= pids[1] <= 2**31 - 1 and (pids[1] == 0 or process_exited(pids[1]))

    def track_browser(self, pid: int) -> None:
        """Record enough ownership to recover after both processes are gone."""
        try:
            pending = self.lock / f".owner-{uuid.uuid4().hex}"
            pending.write_text(json.dumps([os.getpid(), pid]), encoding="utf-8")
            pending.replace(self._owner)
        except OSError:
            raise ConfigurationError(MSG_LOCAL_PROFILE_OWNER) from None

    def release(self) -> None:
        if self._removed is None:
            self._remove_endpoint()
        self._remove_claim()

    def _remove_claim(self) -> None:
        # Preserve the ownership record if renaming fails. New claims use a new directory.
        if self._removed is None:
            removed = self.lock.with_name(f".released-{uuid.uuid4().hex}")
            self.lock.rename(removed)
            self._removed = removed
        shutil.rmtree(self._removed)
        self._removed = None

    def _remove_endpoint(self) -> None:
        (self.path / LOCAL_DEVTOOLS_PORT_FILE).unlink(missing_ok=True)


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
