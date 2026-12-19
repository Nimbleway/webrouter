"""The fake vendor: plays scripted steps for every provider it backs, books each call and opens the jobs it accepts."""

from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field

import httpx
from tests.fixtures.fake_provider.ledger import KEYLESS, UNKNOWN, Call, Ledger, Step

from web_router import registry

FAKE_HOST = "{provider}.fake-vendor.invalid"
"""The host its errors name: ``.invalid`` never resolves, so nothing here can reach a real server."""
MSG_DISCONNECT = "Server disconnected without sending a response."


@dataclass
class FakeJob:
    """A research or browse job the vendor accepted: it reports running for its first ``polls`` polls, then ends."""

    job_id: str
    provider: str
    alias: str
    polls: int
    fails_with: str | None = None
    charge_usd: float = 0.0
    """What the vendor billed for the submission; the finished answer reports it."""
    cancelled: bool = False
    polled: int = field(default=0)


class FakeVendor:
    """A deterministic stand-in for any number of web vendors, sharing one :class:`Ledger`.

    ``credentials`` maps each key a test hands a provider to the alias the ledger books it under, so a test asserts
    which account a call carried without the key ever being stored. Steps are scripted per provider and method with
    :meth:`script`; a call with nothing scripted is ``Step.ok()``.
    """

    def __init__(self, credentials: Mapping[str, str] | None = None) -> None:
        self.ledger = Ledger()
        self.jobs: dict[str, FakeJob] = {}
        self._aliases = dict(credentials or {})
        self._scripts: dict[tuple[str, str], deque[Step]] = {}
        self._lock = threading.Lock()

    # -- Scripting -----------------------------------------------------------

    def script(self, provider: str, method: str, *steps: Step) -> FakeVendor:
        """Queue ``steps`` for ``provider``'s next ``method`` calls, played in order; returns the vendor to chain."""
        with self._lock:
            self._scripts.setdefault((provider, method), deque()).extend(steps)
        return self

    def pending(self) -> dict[tuple[str, str], int]:
        """The steps scripted but not yet played, by ``(provider, method)``: a test asserts this is empty."""
        with self._lock:
            return {key: len(steps) for key, steps in self._scripts.items() if steps}

    def alias(self, api_key: str | None) -> str:
        """The alias ``api_key`` is booked under."""
        if not api_key:
            return KEYLESS
        return self._aliases.get(api_key, UNKNOWN)

    # -- Serving -------------------------------------------------------------

    def serve(self, provider: str, method: str, api_key: str | None, subject: str, accept: _Accept = None) -> Call:
        """Play the next step for a sync call: wait, book it, run ``accept`` if taken on, then answer or raise."""
        step = self._next(provider, method)
        if step.delay_s:
            time.sleep(step.delay_s)
        return self._settle(provider, method, api_key, subject, step, accept)

    async def aserve(
        self, provider: str, method: str, api_key: str | None, subject: str, accept: _Accept = None
    ) -> Call:
        """Async counterpart of :meth:`serve`: the delay yields to the event loop."""
        step = self._next(provider, method)
        if step.delay_s:
            await asyncio.sleep(step.delay_s)
        return self._settle(provider, method, api_key, subject, step, accept)

    def open_job(self, call: Call, step: Step) -> None:
        """Start the job an accepted submission ``call`` asked for, under the call's attempt id."""
        job = FakeJob(call.attempt_id, call.provider, call.alias, step.polls, step.job_fails, call.charge_usd)
        with self._lock:
            self.jobs[job.job_id] = job

    def _next(self, provider: str, method: str) -> Step:
        with self._lock:
            steps = self._scripts.get((provider, method))
            return steps.popleft() if steps else Step.ok()

    def _settle(
        self, provider: str, method: str, api_key: str | None, subject: str, step: Step, accept: _Accept
    ) -> Call:
        call = self.ledger.book(provider, method, self.alias(api_key), subject, step)
        if step.accepted and accept is not None:
            accept(call, step)
        if step.fate == "ok":
            return call
        raise _failure(provider, method, step)

    # -- Plugging in ---------------------------------------------------------

    @contextmanager
    def installed(self, *names: str, methods: Iterable[str] | None = None) -> Iterator[FakeVendor]:
        """Register a provider of this vendor under each of ``names`` for ``methods`` (all of them by default).

        They are custom backends of the library's registry for the block, and gone after it. A name already
        registered as a custom backend for one of the methods is refused, so leaving the block never removes it.
        """
        from tests.fixtures.fake_provider.providers import REGISTRIES, provider_class

        chosen = list(methods or REGISTRIES)
        taken = [(m, n) for n in names for m in chosen if registry.is_custom(m, n)]
        if taken:
            raise ValueError(f"already registered as custom backends: {taken}")
        done: list[tuple[str, str]] = []
        try:
            for name in names:
                for method in chosen:
                    REGISTRIES[method][0](name, provider_class(self, method, name))
                    done.append((method, name))
            yield self
        finally:
            for method, name in reversed(done):
                REGISTRIES[method][1](name)


_Accept = Callable[[Call, Step], None] | None
"""What to do once the vendor takes a call on, before it answers or loses the answer: open a job, say."""


def _failure(provider: str, method: str, step: Step) -> httpx.HTTPError:
    """The transport error a ``fail``, ``disconnect`` or ``lost`` step raises, as a real HTTP client would."""
    request = httpx.Request("POST", f"https://{FAKE_HOST.format(provider=provider)}/{method}")
    if step.fate == "fail":
        response = httpx.Response(step.status, request=request, json={"error": f"scripted {step.status}"})
        return httpx.HTTPStatusError(f"HTTP {step.status} from {provider}", request=request, response=response)
    return httpx.RemoteProtocolError(MSG_DISCONNECT, request=request)
