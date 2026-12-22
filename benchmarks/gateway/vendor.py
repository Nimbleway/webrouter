"""The fake vendor, replaying a trace: each call's attempts play as planned, whatever order threads arrive in."""

from __future__ import annotations

import enum
import threading
from decimal import Decimal
from typing import Any

import httpx
from benchmarks.gateway.trace import Trace
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider.ledger import Call
from tests.gateway.accounting.schema import settled_micros


class Seen(enum.Enum):
    """How an attempt ended, as the gateway can tell it from the response alone."""

    ANSWERED = "answered"
    """The vendor answered and reported its cost."""
    REFUSED = "refused"
    """An HTTP error status: the vendor took nothing on, so nothing is owed."""
    AMBIGUOUS = "ambiguous"
    """The connection dropped: the vendor may have billed, so the gateway charges the estimate."""


class TraceVendor(FakeVendor):
    def __init__(self, trace: Trace) -> None:
        super().__init__()
        self._plan = {(c.subject, a.provider): a for c in trace.calls for a in c.attempts}
        self._local = threading.local()

    def bind(self, gate: Any) -> None:
        """Route this thread's attempts through ``gate``: its ``before`` may refuse, its ``after`` takes the charge."""
        self._local.gate = gate

    def serve(self, provider: str, method: str, api_key: str | None, subject: str, accept: Any = None) -> Call:
        attempt = self._plan[(subject, provider)]
        gate = self._local.gate
        gate.before(subject, attempt)
        self._local.step = attempt.step()
        try:
            call = super().serve(provider, method, api_key, subject, accept)
        except httpx.HTTPStatusError:
            gate.after(subject, attempt, Seen.REFUSED, 0)
            raise
        except httpx.TransportError:
            gate.after(subject, attempt, Seen.AMBIGUOUS, attempt.estimate_micros)
            raise
        gate.after(subject, attempt, Seen.ANSWERED, settled_micros(Decimal(str(call.charge_usd))))
        return call

    def _next(self, provider: str, method: str) -> Step:
        step: Step = self._local.step
        return step
