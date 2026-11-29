"""Wait for a downloader fixture's startup handshake before checking its cleanup."""

from __future__ import annotations

import asyncio
import time
from pathlib import Path


def wait_started(marker: Path) -> None:
    deadline = time.monotonic() + 3
    while not marker.exists():
        if time.monotonic() >= deadline:
            raise TimeoutError("downloader helper did not start")
        time.sleep(0.01)


async def await_started(marker: Path) -> None:
    await asyncio.to_thread(wait_started, marker)
