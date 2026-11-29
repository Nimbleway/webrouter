"""Run the caption downloader with ownership of its helper processes."""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryFile

from web_router.constants_youtube_captions import CAPTIONS_OUTPUT_POLL
from web_router.providers.youtube_output import check_output, read_output


def run_captions(
    command: list[str], timeout: float, directory: Path | None = None
) -> subprocess.CompletedProcess[bytes]:
    """Collect one download, stopping its helpers before returning or raising."""
    if os.name == "nt":
        from web_router.providers.youtube_windows import WindowsDownload

        return WindowsDownload().run(command, timeout, directory)
    with (
        TemporaryFile() as stdout,
        TemporaryFile() as stderr,
        subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, start_new_session=True
        ) as process,
    ):
        deadline = time.monotonic() + timeout
        try:
            while process.poll() is None:
                check_output(stdout, stderr, directory)
                left = deadline - time.monotonic()
                if left <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                time.sleep(min(CAPTIONS_OUTPUT_POLL, left))
        finally:
            _kill_tree(process.pid)
            if process.poll() is None:
                process.kill()
            process.wait()
        check_output(stdout, stderr, directory)
        return subprocess.CompletedProcess(command, process.returncode, read_output(stdout), read_output(stderr))


async def arun_captions(
    command: list[str], timeout: float, directory: Path | None = None
) -> subprocess.CompletedProcess[bytes]:
    """Collect one async download, including cleanup when its caller cancels."""
    if os.name == "nt":
        from web_router.providers.youtube_windows import WindowsDownload

        download = WindowsDownload()
        task = asyncio.create_task(asyncio.to_thread(download.run, command, timeout, directory))
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            download.close()
            with contextlib.suppress(Exception):
                await task
            raise
    with TemporaryFile() as stdout, TemporaryFile() as stderr:
        process = await asyncio.create_subprocess_exec(
            *command, stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr, start_new_session=True
        )
        deadline = time.monotonic() + timeout
        try:
            while process.returncode is None:
                check_output(stdout, stderr, directory)
                left = deadline - time.monotonic()
                if left <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                await asyncio.sleep(min(CAPTIONS_OUTPUT_POLL, left))
        finally:
            _kill_tree(process.pid)
            if process.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    process.kill()
            await process.wait()
        check_output(stdout, stderr, directory)
        return subprocess.CompletedProcess(command, process.returncode or 0, read_output(stdout), read_output(stderr))


def _kill_tree(pid: int) -> None:
    # Helpers belong to the downloader's process group even when the parent has already exited.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pid, signal.SIGKILL)
