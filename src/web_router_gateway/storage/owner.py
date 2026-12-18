"""One process owns a SQLite database: an OS lock on a file beside it, held for the process's lifetime.

The lock is taken before migrations or serving and released only by :meth:`SqliteOwner.release` or by
the process ending, so a paused owner (SIGSTOP, a laptop asleep) still owns the database when it
resumes, and a second process is refused however long the first was quiet. Ownership is never
inferred from a heartbeat's age. A file system that cannot lock fails closed.
"""

from __future__ import annotations

import errno
import os
import sys
from pathlib import Path
from typing import TextIO

from web_router_gateway.constants import PROG
from web_router_gateway.storage.errors import GatewayStoreError

LOCK_SUFFIX = ".lock"
_HELD = frozenset({errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK})

MSG_OWNED = (
    f"another {PROG} process owns {{path}}: SQLite serves one process. Stop that process, "
    "or use PostgreSQL to run several"
)
MSG_NO_LOCKS = "cannot lock {path} ({reason}): keep the SQLite database on a local file system"


def lock_path(database: Path) -> Path:
    """The lock file for a canonical database path."""
    return database.with_name(database.name + LOCK_SUFFIX)


class SqliteOwner:
    """The process-lifetime lock on one SQLite database. Use :func:`acquire` to take it."""

    def __init__(self, database: Path, handle: TextIO) -> None:
        self.database = database
        self._handle: TextIO | None = handle

    @property
    def held(self) -> bool:
        return self._handle is not None

    def release(self) -> None:
        """Give up ownership; closing the file drops the OS lock. Safe to call twice."""
        if self._handle is not None:
            self._handle.close()
            self._handle = None


def acquire(database: Path) -> SqliteOwner:
    """Own ``database`` (a canonical path) or raise :class:`GatewayStoreError` saying why not."""
    path = lock_path(database)
    # Never through a symlink: a planted link would aim the pid write at another file.
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    handle = os.fdopen(descriptor, "r+", encoding="utf-8")
    try:
        lock_file(handle)
    except OSError as exc:
        handle.close()
        if exc.errno in _HELD:
            raise GatewayStoreError(MSG_OWNED.format(path=database)) from None
        reason = exc.strerror or type(exc).__name__
        raise GatewayStoreError(MSG_NO_LOCKS.format(path=path, reason=reason)) from None
    _record_pid(handle)
    return SqliteOwner(database, handle)


def lock_file(handle: TextIO) -> None:
    """Take the OS lock on ``handle`` without waiting; raises :class:`OSError` when it is held or unsupported."""
    if sys.platform == "win32":  # pragma: no cover -- exercised only on Windows
        import msvcrt

        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _record_pid(handle: TextIO) -> None:
    """Write the owner's pid for an operator to read; nothing decides ownership from it."""
    if sys.platform == "win32":  # pragma: no cover -- the locked byte cannot be rewritten there
        return
    handle.seek(0)
    handle.truncate()
    handle.write(f"{os.getpid()}\n")
    handle.flush()
