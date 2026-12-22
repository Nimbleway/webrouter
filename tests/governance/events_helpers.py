"""What the governance event tests read off the events a sink heard."""

from __future__ import annotations

from web_router.governance import GovernanceEvent


def told(events: list[GovernanceEvent]) -> list[tuple[str, str | None]]:
    """Each event's outcome and backend, in the order they came."""
    return [(event.outcome, event.provider) for event in events]
