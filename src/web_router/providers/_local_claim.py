"""Process checks and serialization for recovering saved-profile claims."""

from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator


@contextmanager
def claim_guard(path: Path) -> Iterator[None]:
    """Serialize claims and recovery across processes using a stable file."""
    with path.open("ab") as guard:
        guard.seek(0)
        if sys.platform == "win32":
            import msvcrt

            msvcrt.locking(guard.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(guard.fileno(), fcntl.LOCK_EX)
        yield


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
