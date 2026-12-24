"""Starting a local browser tied to the process that launched it, however that process ends.

``atexit`` and ``weakref.finalize`` cover a normal exit, but not ``SIGTERM`` without a handler, nor ``SIGKILL``.
The kernel closes a dead process's descriptors in every case, and Chromium launched with
:data:`~web_router.constants_local.LOCAL_BROWSER_PIPE_ARG` exits once its end of the pipe closes.

A child forked without exec (``multiprocessing``'s ``fork`` start method, a daemonizing owner) inherits this
process's end, so the browser then lives until the last of them exits too.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from web_router.constants import (
    LOCAL_BROWSER_KILL_TIMEOUT,
    LOCAL_BROWSER_LOG_FILE,
    LOCAL_BROWSER_TERMINATE_TIMEOUT,
)
from web_router.constants_captcha import SOLVER_EXTENSIONS
from web_router.constants_local import LOCAL_BROWSER_PIPE_ARG, LOCAL_BROWSER_PIPE_SCRIPT, LOCAL_BROWSER_PIPE_SHELL
from web_router.providers._local_temp_profile import mark_starting, sweep_abandoned

_SOLVER_KEYS = frozenset(solver.env_key for solver in SOLVER_EXTENSIONS.values())


def launch(command: list[str], root: Path, *, private: bool) -> subprocess.Popen[bytes]:
    """Start the browser. On POSIX its stdin is the lifeline: closing it, or this process ending, stops the browser.

    On Windows, where Chromium takes the pipe as handles instead, there is none and stdin is ``None``. A temporary
    profile (``private`` is false) first clears what killed processes left in the temp directory -- never
    ``root``, whose owner is this process or not recorded yet. The caller then records the browser's PID.
    The browser does not inherit a CAPTCHA solver's key, which its extension is not to have.
    """
    env = {name: value for name, value in os.environ.items() if name not in _SOLVER_KEYS}
    if not private:
        sweep_abandoned()
    stdin = subprocess.DEVNULL
    if os.name == "posix":
        shell = [LOCAL_BROWSER_PIPE_SHELL, "-c", LOCAL_BROWSER_PIPE_SCRIPT]
        command = [*shell, command[0], LOCAL_BROWSER_PIPE_ARG, *command[1:]]
        stdin = subprocess.PIPE
    if private:
        return subprocess.Popen(command, env=env, stdin=stdin, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    # Output goes to a file rather than a pipe: a pipe nobody drains fills up
    # and stalls the browser, and the file is still there to quote on failure.
    with open(root / LOCAL_BROWSER_LOG_FILE, "wb") as log:
        mark_starting(root)
        return subprocess.Popen(command, env=env, stdin=stdin, stdout=log, stderr=subprocess.STDOUT)


def stop(process: subprocess.Popen[bytes]) -> None:
    """End the browser, by force if it does not go when asked. Raises ``TimeoutExpired`` if it survives that too."""
    if process.poll() is not None:
        return
    process.terminate()
    try:
        process.wait(timeout=LOCAL_BROWSER_TERMINATE_TIMEOUT)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=LOCAL_BROWSER_KILL_TIMEOUT)
