"""The fake vendor with two controls a rotation test needs: hold a call mid-flight, and revoke a key.

A held call has reached the vendor -- its key checked, its scripted step taken -- and waits there until the test
releases it, so a test can swap credentials while it is in flight. A revoked key is refused with a 401 from the
moment it is revoked: a call that arrives carrying it is booked under its alias as a ``fail``, so the ledger shows
any attempt that used it.
"""

from __future__ import annotations

import asyncio
import threading
import time
from collections import Counter
from collections.abc import Callable, Mapping

from tests.fixtures.fake_provider import Call, FakeVendor, Step

Accept = Callable[[Call, Step], None] | None
"""What the vendor runs once it takes a call on, as :meth:`FakeVendor.serve` takes it."""

HOLD_TIMEOUT_S = 10.0
"""The longest a held call waits for its release: a test that never releases one fails instead of hanging."""


class Hold:
    """One held call: ``entered`` is set once it reaches the vendor, and it answers once ``release`` is set."""

    def __init__(self) -> None:
        self.entered = threading.Event()
        self.release = threading.Event()

    def wait_entered(self) -> None:
        """Block until the held call has reached the vendor; fail the test if it never does."""
        if not self.entered.wait(HOLD_TIMEOUT_S):
            raise AssertionError("the held call never reached the vendor")


class RotatingVendor(FakeVendor):
    """A :class:`FakeVendor` whose calls can be held by subject and whose keys can be revoked."""

    def __init__(self, credentials: Mapping[str, str]) -> None:
        super().__init__(credentials)
        self._holds: dict[str, Hold] = {}
        self._revoked: set[str] = set()
        self._in_flight: Counter[str] = Counter()
        self.overlapped = False
        """Whether calls from two callers were at the vendor at once; a caller is its subject's first ``-`` part."""

    def hold(self, subject: str) -> Hold:
        """Hold the next call about ``subject`` once it reaches the vendor, until the test releases it."""
        hold = Hold()
        with self._lock:
            self._holds[subject] = hold
        return hold

    def revoke(self, *api_keys: str) -> None:
        """Refuse every call that arrives carrying one of ``api_keys`` from now on."""
        with self._lock:
            self._revoked.update(api_keys)

    def serve(self, provider: str, method: str, api_key: str | None, subject: str, accept: Accept = None) -> Call:
        step, hold = self._arrive(provider, method, api_key, subject)
        try:
            if hold is not None and not hold.release.wait(HOLD_TIMEOUT_S):
                raise AssertionError(f"the held call about {subject!r} was never released")
            if step.delay_s:
                time.sleep(step.delay_s)
        finally:
            self._leave(subject)
        return self._settle(provider, method, api_key, subject, step, accept)

    async def aserve(
        self, provider: str, method: str, api_key: str | None, subject: str, accept: Accept = None
    ) -> Call:
        step, hold = self._arrive(provider, method, api_key, subject)
        try:
            if hold is not None and not await asyncio.to_thread(hold.release.wait, HOLD_TIMEOUT_S):
                raise AssertionError(f"the held call about {subject!r} was never released")
            if step.delay_s:
                await asyncio.sleep(step.delay_s)
        finally:
            self._leave(subject)
        return self._settle(provider, method, api_key, subject, step, accept)

    def _arrive(self, provider: str, method: str, api_key: str | None, subject: str) -> tuple[Step, Hold | None]:
        """The step this call plays, a 401 when its key is revoked, and its hold, if one waits for it.

        A call carrying a revoked key never reaches the script, so the steps queued for the others stay in order.
        """
        with self._lock:
            hold = self._holds.pop(subject, None)
            revoked = api_key in self._revoked
            self._in_flight[_caller(subject)] += 1
            self.overlapped = self.overlapped or len(+self._in_flight) > 1
        if hold is not None:
            hold.entered.set()
        return (Step.fail(401) if revoked else self._next(provider, method)), hold

    def _leave(self, subject: str) -> None:
        with self._lock:
            self._in_flight[_caller(subject)] -= 1


def _caller(subject: str) -> str:
    return subject.split("-", 1)[0]
