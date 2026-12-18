"""The fake vendor's books: each scripted step it can play, and every call it saw, in order, with what it cost."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Literal

Fate = Literal["ok", "fail", "disconnect", "lost"]
"""How the vendor treats one call.

``ok`` accepts and answers. ``fail`` refuses with an HTTP status, before accepting anything. ``disconnect`` drops the
connection before accepting anything. ``lost`` accepts, charges and does the work, then drops the connection before
the answer reaches the caller: the ambiguous acceptance a retry must not pay for twice.
"""

KEYLESS = "keyless"
"""The alias a call carrying no key is booked under."""
UNKNOWN = "unknown"
"""The alias a call carrying a key the vendor was not told about is booked under; the key itself is never kept."""


@dataclass(frozen=True)
class Step:
    """One scripted call: its fate, how long the vendor takes, what it charges and, for a job, how it runs."""

    fate: Fate = "ok"
    charge_usd: float = 0.0
    delay_s: float = 0.0
    status: int = 503
    """The HTTP status a ``fail`` step answers with."""
    polls: int = 0
    """For a job submission: how many polls report it running before it ends."""
    job_fails: str | None = None
    """For a job submission: the detail it ends with as ``failed``; ``None`` ends it ``completed``."""

    @classmethod
    def ok(cls, charge_usd: float = 0.0, *, delay_s: float = 0.0, polls: int = 0, job_fails: str | None = None) -> Step:
        """Accept and answer, charging ``charge_usd``."""
        return cls("ok", charge_usd, delay_s, polls=polls, job_fails=job_fails)

    @classmethod
    def fail(cls, status: int = 503, *, delay_s: float = 0.0) -> Step:
        """Refuse with ``status`` and charge nothing."""
        return cls("fail", 0.0, delay_s, status=status)

    @classmethod
    def disconnect(cls, *, delay_s: float = 0.0) -> Step:
        """Drop the connection before accepting: nothing ran, nothing charged."""
        return cls("disconnect", 0.0, delay_s)

    @classmethod
    def lost(cls, charge_usd: float = 0.0, *, delay_s: float = 0.0, polls: int = 0) -> Step:
        """Accept, charge and run, then lose the response on the way back."""
        return cls("lost", charge_usd, delay_s, polls=polls)

    @property
    def accepted(self) -> bool:
        """Whether the vendor took the work on: it then charges, and a job it starts exists."""
        return self.fate in ("ok", "lost")


@dataclass(frozen=True)
class Call:
    """One call as the vendor booked it."""

    seq: int
    """Its place in the order every provider of this vendor was called, from 1."""
    provider: str
    method: str
    """``search``, ``extract``, ``answer``, ``live_data``, or a job's ``research.submit``, ``browse.poll``, ...."""
    alias: str
    """Which credential it carried, by the alias the vendor was given for it, :data:`KEYLESS` or :data:`UNKNOWN`."""
    attempt_id: str
    """The id the vendor gave this attempt; an accepted call returns it as ``request_id`` or as its job id."""
    subject: str
    """What it asked about: the query, the URLs, the source name or the job id."""
    fate: Fate
    charge_usd: float
    """What the vendor billed for it: the step's charge when accepted, else 0."""

    def row(self) -> tuple[str, str, str, str, float]:
        """``(provider, method, alias, fate, charge_usd)``: the shape most assertions compare."""
        return (self.provider, self.method, self.alias, self.fate, self.charge_usd)


class Ledger:
    """Every call the vendor saw, in order; safe to append to from threads and event loops alike."""

    def __init__(self) -> None:
        self._calls: list[Call] = []
        self._lock = threading.Lock()

    def book(self, provider: str, method: str, alias: str, subject: str, step: Step) -> Call:
        """Append the call ``step`` decided, numbering it and its attempt id."""
        with self._lock:
            seq = len(self._calls) + 1
            call = Call(
                seq=seq,
                provider=provider,
                method=method,
                alias=alias,
                attempt_id=f"att-{seq:04d}",
                subject=subject,
                fate=step.fate,
                charge_usd=step.charge_usd if step.accepted else 0.0,
            )
            self._calls.append(call)
            return call

    @property
    def calls(self) -> tuple[Call, ...]:
        """The calls so far, oldest first."""
        with self._lock:
            return tuple(self._calls)

    def rows(self) -> list[tuple[str, str, str, str, float]]:
        """Each call's :meth:`Call.row`, oldest first."""
        return [call.row() for call in self.calls]

    def charged(self, provider: str | None = None) -> float:
        """The total billed, for one provider or all of them."""
        return round(sum(c.charge_usd for c in self.calls if provider in (None, c.provider)), 10)
