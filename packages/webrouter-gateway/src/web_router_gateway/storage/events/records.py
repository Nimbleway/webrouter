"""What a settling call records about itself: the call, its ordered attempts and the domains it reached.

Every field is an identifier, a code, a number or a registrable domain, checked when the record is
built: there is nowhere to put a prompt, a URL, a parameter, free text or a secret. A cost nobody
knows is ``None`` and is stored as ``NULL``, never as zero and never as a share of the call's total.
"""

from __future__ import annotations

from dataclasses import dataclass, fields

from web_router_gateway.storage.events.clean import Check, code, domain, identifier, micros, position, refused, required

_ATTEMPT_CHECKS: dict[str, Check] = {
    "provider": required(code),
    "outcome": required(code),
    "mode": code,
    "error_class": identifier,
    "latency_ms": micros,
    "estimated_micros": micros,
}
_CALL_CHECKS: dict[str, Check] = {
    "request_id": identifier,
    "decision_id": identifier,
    "key_id": identifier,
    "team_id": identifier,
    "method": code,
    "selected_backend": code,
    "answered_position": position,
    "outcome": code,
    "estimated_micros": micros,
    "total_ms": micros,
}
_COLLECTIONS = frozenset({"attempts", "domains"})


def _check_fields(record: AttemptRecord | CallRecord, checks: dict[str, Check]) -> None:
    """Refuse any field its column would refuse; the error names the field, never the value.

    Each field has its own check, so a field added without one fails here, not in the database.
    """
    for field in fields(record):
        if field.name not in _COLLECTIONS:
            checks[field.name](getattr(record, field.name), field.name)


@dataclass(frozen=True)
class AttemptRecord:
    """One dispatched attempt, in the order it ran."""

    provider: str
    outcome: str
    """answered, failed or empty; a skipped candidate was never dispatched and has no attempt."""
    mode: str | None = None
    error_class: str | None = None
    """An HTTP status or error class, never an exception's message."""
    latency_ms: int | None = None
    estimated_micros: int | None = None

    def __post_init__(self) -> None:
        _check_fields(self, _ATTEMPT_CHECKS)


@dataclass(frozen=True)
class CallRecord:
    """One billed stage of a request, as its spend event records it."""

    request_id: str | None = None
    decision_id: str | None = None
    key_id: str | None = None
    team_id: str | None = None
    method: str | None = None
    selected_backend: str | None = None
    answered_position: int | None = None
    outcome: str | None = None
    estimated_micros: int | None = None
    total_ms: int | None = None
    attempts: tuple[AttemptRecord, ...] = ()
    domains: tuple[str, ...] = ()
    """Registrable domains the call reached, one access event each.

    The caller reduces each host to its registrable domain with a public-suffix list before building
    the record; the record checks the shape and refuses a label that holds a digest or token.
    """

    def __post_init__(self) -> None:
        _check_fields(self, _CALL_CHECKS)
        if not all(isinstance(attempt, AttemptRecord) for attempt in self.attempts):
            raise refused("attempts", "a tuple of AttemptRecord")
        for reached in self.domains:
            domain(reached if isinstance(reached, str) else "")
        if len(set(self.domains)) != len(self.domains):
            raise refused("domains", "a tuple of distinct registrable domains")
