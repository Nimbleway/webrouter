"""Managing the local browser's saved profiles."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import shutil
import stat
import uuid
from pathlib import Path

from web_router.constants import (
    LOCAL_BROWSER_PROFILE_DIR,
    LOCAL_DEVTOOLS_PORT_FILE,
)
from web_router.constants_local import (
    LOCAL_BROWSER_OWNER_FILE,
    LOCAL_SAVED_PROFILE_LOCK_DIR,
    LOCAL_SAVED_PROFILES_DIR,
    MSG_LOCAL_NOT_DISCARDED,
    MSG_LOCAL_PROFILE_DIRECTORY,
    MSG_LOCAL_PROFILE_IN_USE,
    MSG_LOCAL_PROFILE_NAME,
    MSG_LOCAL_PROFILE_OPT_IN,
    MSG_LOCAL_PROFILE_OWNER,
    MSG_LOCAL_PROFILE_PERMISSIONS,
    MSG_LOCAL_PROFILE_RECOVERY,
    MSG_LOCAL_PROFILE_STALE_ENDPOINT,
    MSG_LOCAL_PROFILE_STORAGE,
    MSG_LOCAL_PROFILE_UNLOCK_FAILED,
)
from web_router.exceptions import ConfigurationError
from web_router.providers._local_claim import claim_guard, process_exited
from web_router.providers._local_temp_profile import remove_profile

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


def discard(saved: SavedProfile | None, root: Path) -> None:
    """Give up a profile no browser was started on."""
    if saved is None:
        if (error := remove_profile(root)) is not None:
            _LOG.warning(MSG_LOCAL_NOT_DISCARDED, root, error)
        return
    try:
        saved.release()
    except OSError:
        _LOG.warning(MSG_LOCAL_PROFILE_UNLOCK_FAILED)
