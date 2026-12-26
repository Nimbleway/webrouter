"""What this container used, so an operator can size the next one. It serves one session, so that is the session's."""

from __future__ import annotations

from web_router_gateway.browser_worker.constants import CGROUP, MSG_USED, MSG_USED_UNKNOWN


def used() -> str:
    """The most memory and all the processor time so far, from the kernel's own count of the container."""
    try:
        memory = int((CGROUP / "memory.peak").read_text())
        lines = (CGROUP / "cpu.stat").read_text().splitlines()
        microseconds = next(int(line.split()[1]) for line in lines if line.startswith("usage_usec "))
    except (OSError, ValueError, StopIteration):  # an older kernel, or no container
        return MSG_USED_UNKNOWN
    return MSG_USED.format(mib=memory / (1 << 20), seconds=microseconds / 1e6)
