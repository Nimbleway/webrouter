"""What the governance event tests read off the events a sink heard."""

from __future__ import annotations

import asyncio
from typing import Any

from web_router.governance import GovernanceEvent


def told(events: list[GovernanceEvent]) -> list[tuple[str, str | None]]:
    """Each event's outcome and backend, in the order they came."""
    return [(event.outcome, event.provider) for event in events]


def finished(answered: Any) -> Any:
    """A sync call's answer as it is, an async one's awaited: one body tests both routers."""
    return asyncio.run(answered) if asyncio.iscoroutine(answered) else answered
