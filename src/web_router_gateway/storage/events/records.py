"""What a settling call records about itself: the call, its ordered attempts and the domains it reached.

Every field is an identifier, a code, a number or a registrable domain, checked when the record is
built: there is nowhere to put a prompt, a URL, a parameter, free text or a secret. A cost nobody
knows is ``None`` and is stored as ``NULL``, never as zero and never as a share of the call's total.
"""

from __future__ import annotations

from dataclasses import dataclass, fields

from web_router_gateway.storage.events.clean import Check, code, domain, identifier, micros, refused

_IDENTIFIERS = frozenset({"request_id", "decision_id", "key_id", "team_id", "credential_id", "error_class"})
_COLLECTIONS = frozenset({"attempts", "domains"})
_NUMBERS = frozenset(
    {"answered_position", "estimated_micros", "reported_micros", "latency_ms", "router_ms", "total_ms"}
)


def _check_fields(record: object) -> None:
    """Refuse any field that is not the shape its name says; the error names the field, not the value."""
    for field in fields(record):  # type: ignore[arg-type]
        value = getattr(record, field.name)
        if field.name in _NUMBERS:
            micros(value, field.name)
        elif field.name == "router_timeout":
            if value is not None and not isinstance(value, bool):
                raise refused(field.name, "True, False or None")
        elif field.name not in _COLLECTIONS:
            if value is not None and not isinstance(value, str):
                raise refused(field.name, "text or None")
            check: Check = identifier if field.name in _IDENTIFIERS else code
            check(value, field.name)


@dataclass(frozen=True)
class AttemptRecord:
    """One dispatched attempt, in the order it ran."""

    provider: str
    outcome: str
    """answered, failed or empty; a skipped candidate was never dispatched and has no attempt."""
    mode: str | None = None
    credential_id: str | None = None
    error_class: str | None = None
    """An HTTP status or error class, never an exception's message."""
    latency_ms: int | None = None
    estimated_micros: int | None = None
    reported_micros: int | None = None
    """What the vendor reported for this attempt alone; ``None`` when it reported nothing."""
    cost_source: str | None = None

    def __post_init__(self) -> None:
        _check_fields(self)


@dataclass(frozen=True)
class CallRecord:
    """One billed stage of a request, as its spend event records it."""

    request_id: str | None = None
    decision_id: str | None = None
    stage: str | None = None
    key_id: str | None = None
    team_id: str | None = None
    method: str | None = None
    router: str | None = None
    prefer: str | None = None
    selected_backend: str | None = None
    selected_mode: str | None = None
    answered_position: int | None = None
    outcome: str | None = None
    cost_source: str | None = None
    """reported or estimated: where the settled amount came from."""
    estimated_micros: int | None = None
    router_ms: int | None = None
    router_timeout: bool | None = None
    total_ms: int | None = None
    attempts: tuple[AttemptRecord, ...] = ()
    domains: tuple[str, ...] = ()
    """Registrable domains the call reached; one access event each."""

    def __post_init__(self) -> None:
        _check_fields(self)
        if not all(isinstance(attempt, AttemptRecord) for attempt in self.attempts):
            raise refused("attempts", "a tuple of AttemptRecord")
        for reached in self.domains:
            domain(reached if isinstance(reached, str) else "")
        if len(set(self.domains)) != len(self.domains):
            raise refused("domains", "a tuple of distinct registrable domains")
