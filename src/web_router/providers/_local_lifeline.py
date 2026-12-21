"""A pipe that stops a local browser when the process that launched it ends, however it ends.

``atexit`` and ``weakref.finalize`` cover a normal exit, but not ``SIGTERM`` without a handler, nor ``SIGKILL``.
The kernel closes a dead process's descriptors in every case, and Chromium launched with
:data:`~web_router.constants_local.LOCAL_BROWSER_PIPE_ARG` exits once its end of the pipe closes.

A child forked without exec (``multiprocessing``'s ``fork`` start method, a daemonizing owner) inherits this
process's ends, so the browser then lives until the last of them exits too.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
from pathlib import Path
from typing import Any

from web_router.constants import LOCAL_BROWSER_LOG_FILE
from web_router.constants_local import LOCAL_BROWSER_PIPE_ARG, LOCAL_BROWSER_PIPE_FDS, LOCAL_BROWSER_PIPE_MIN_FD
from web_router.providers._local_profile import record_owner, sweep_abandoned


class Lifeline:
    """The browser's two pipe ends until launch, and this process's two ends until the browser stops."""

    def __init__(self) -> None:
        import fcntl

        self._child: tuple[int, ...] = ()
        self._writer = self._reader = -1
        originals: list[int] = []  # the browser's ends, read then write, before they are moved clear of 3 and 4
        try:
            browser_reads, self._writer = os.pipe()
            originals.append(browser_reads)
            self._reader, browser_writes = os.pipe()
            originals.append(browser_writes)
            for fd in originals:
                self._child = (*self._child, fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, LOCAL_BROWSER_PIPE_MIN_FD))
        except BaseException:
            self.close()
            raise
        finally:
            _close(tuple(originals))

    def popen_options(self) -> dict[str, Any]:
        return {"pass_fds": LOCAL_BROWSER_PIPE_FDS, "preexec_fn": self._place}

    def _place(self) -> None:
        # Runs in the forked child before exec. Another thread may have held a lock at the fork, so this
        # takes none: two dup2 calls, nothing else. The originals are close-on-exec; the browser keeps 3 and 4.
        # A preexec_fn costs subprocess its vfork fast path and is refused in subinterpreters; Chromium reads
        # the pipe only on 3 and 4, and subprocess has no other way to place a descriptor at a given number.
        os.dup2(self._child[0], LOCAL_BROWSER_PIPE_FDS[0])
        os.dup2(self._child[1], LOCAL_BROWSER_PIPE_FDS[1])

    def launched(self) -> None:
        """Drop the browser's ends here, once it holds its own copies."""
        _close(self._child)
        self._child = ()

    def close(self) -> None:
        """Let go of the browser. Safe to call more than once."""
        _close((*self._child, self._writer, self._reader))
        self._child = ()
        self._writer = self._reader = -1


def open_lifeline() -> Lifeline | None:
    """A lifeline on POSIX; ``None`` on Windows, where Chromium takes the pipe as handles instead."""
    return Lifeline() if os.name == "posix" else None


def launch(command: list[str], root: Path, *, private: bool) -> tuple[subprocess.Popen[bytes], Lifeline | None]:
    """Start the browser tied to this process by a lifeline, where the platform has one.

    A temporary profile (``private`` is false) first clears what killed processes left in the temp directory --
    ``root`` itself has no owner record yet, so it is never among them -- then records its own owner.
    """
    if not private:
        sweep_abandoned()
    lifeline = open_lifeline()
    options: dict[str, Any] = {"stdin": subprocess.DEVNULL}
    if lifeline is not None:
        command = [command[0], LOCAL_BROWSER_PIPE_ARG, *command[1:]]
        options.update(lifeline.popen_options())
    try:
        if private:
            process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options)
        else:
            # Output goes to a file rather than a pipe: a pipe nobody drains fills up
            # and stalls the browser, and the file is still there to quote on failure.
            with open(root / LOCAL_BROWSER_LOG_FILE, "wb") as log:
                process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, **options)
    except BaseException:
        if lifeline is not None:
            lifeline.close()
        raise
    if lifeline is not None:
        lifeline.launched()
    if not private:
        record_owner(root, process.pid)
    return process, lifeline


def let_go(lifeline: Lifeline | None) -> None:
    """Close ``lifeline``, if there is one: only once its browser is stopped, or the browser exits on its own."""
    if lifeline is not None:
        lifeline.close()


def _close(fds: tuple[int, ...]) -> None:
    for fd in fds:
        if fd >= 0:
            with contextlib.suppress(OSError):
                os.close(fd)
