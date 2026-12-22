"""Process checks and serialization for recovering saved-profile claims."""

from __future__ import annotations

import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import IO, TYPE_CHECKING

from web_router.constants_local import LOCAL_GUARD_POLL

if TYPE_CHECKING:
    from collections.abc import Iterator


@contextmanager
def claim_guard(path: Path, timeout: float | None = None) -> Iterator[None]:
    """Serialize claims and recovery across processes using a stable file.

    The operating system lets go of it when its process ends, however it ends.

    Raises:
        TimeoutError: if ``timeout`` seconds pass and another process still holds it.
    """
    with path.open("ab") as guard:
        guard.seek(0)
        if timeout is not None:
            _wait(guard, time.monotonic() + timeout)
        elif sys.platform == "win32":
            import msvcrt

            msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(guard.fileno(), fcntl.LOCK_EX)
        yield


def _wait(guard: IO[bytes], deadline: float) -> None:
    while not _taken(guard):
        if time.monotonic() >= deadline:
            raise TimeoutError
        time.sleep(LOCAL_GUARD_POLL)


def _taken(guard: IO[bytes]) -> bool:
    """Take the lock if nobody holds it."""
    try:
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, PermissionError):
        return False
    return True


def process_exited(pid: int) -> bool:
    """Return true only when the OS confirms that no running process owns the PID."""
    if sys.platform == "win32":
        return _windows_process_exited(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    return sys.platform.startswith("linux") and _linux_process_is_zombie(pid)


def _linux_process_is_zombie(pid: int) -> bool:
    # A killed orphan can remain in the process table until its parent reaps it.
    try:
        status = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return status.rpartition(") ")[2].split(" ", 1)[0] == "Z"


if sys.platform == "win32":

    def _windows_process_exited(pid: int) -> bool:
        import ctypes
        from ctypes import wintypes

        synchronize = 0x00100000
        invalid_parameter = 87  # OpenProcess cannot open a nonexistent PID.
        signaled = 0
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        handle = kernel.OpenProcess(synchronize, False, pid)
        if not handle:
            return int(ctypes.get_last_error()) == invalid_parameter
        try:
            return int(kernel.WaitForSingleObject(handle, 0)) == signaled
        finally:
            kernel.CloseHandle(handle)
