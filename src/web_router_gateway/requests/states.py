"""The values a claim passes around: its state, its scope, and the holder's handle on it."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class ClaimState(StrEnum):
    CLAIMED = "claimed"  # held, and nothing has been sent to a provider yet
    DISPATCHED = "dispatched"  # sent; the provider may charge from here on
    COMPLETED = "completed"
    UNCERTAIN = "uncertain"  # sent, and the outcome was lost: never sent again


@dataclass(frozen=True)
class Scope:
    """Whose retry key this is: one virtual key (by kid, stable across rotation), one operation."""

    kid: str
    team: str
    operation: str
    key_hash: str

    def columns(self) -> dict[str, str]:
        return {"kid": self.kid, "team": self.team, "operation": self.operation, "key_hash": self.key_hash}


@dataclass(frozen=True)
class Claim:
    """The holder's handle: ``token`` fences out a holder whose lease another worker took over.

    ``request_id`` is the original request's ID, which a resumed claim keeps.
    """

    request_id: str
    token: int
    resumed: bool
