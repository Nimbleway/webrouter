"""What a job does with an answer before anyone sees it: metered once, then held for its router's policy hooks."""

from __future__ import annotations

import threading
from collections.abc import Callable
from typing import Any, Generic, Protocol, TypeVar, cast

_ProgressT = TypeVar("_ProgressT")


class Gate(Protocol):
    """Holds back a job's answer until it is checked: :class:`web_router.hooks_jobs.JobGate`."""

    @property
    def holding(self) -> bool: ...
    def held(self, progress: _ProgressT) -> _ProgressT: ...
    def passed(self, progress: _ProgressT) -> _ProgressT: ...
    async def apassed(self, progress: _ProgressT) -> _ProgressT: ...


class _JobAnswer(Generic[_ProgressT]):
    decision: Any
    stamp: Callable[[Any], Any] | None = None  # applied once to the finished answer: what the run took and cost
    gate: Gate | None = None  # set by :meth:`hold`; with none, a poll hands out the answer as it came

    def __init__(self, progress: _ProgressT) -> None:
        self._progress = progress
        self._stamping = threading.RLock()  # one poll at a time: the answer that is metered is the one that is held

    def meter(self, stamp: Callable[[Any], Any]) -> None:
        """Put ``stamp`` on the answer once, as soon as the run has one: now, or when a poll first sees it."""
        self.stamp = stamp
        self._progress = self._stamped(self._progress)

    def hold(self, gate: Gate) -> None:
        """Show no answer from here on that ``gate`` has not passed, one the job already has included."""
        self.gate = gate
        self._progress = self._stamped(self._progress)

    @property
    def awaits_check(self) -> bool:
        """Whether the run has finished with an answer that its gate has not passed: not one that brought none."""
        return self.gate is not None and self.gate.holding and cast(Any, self._progress).response is None

    def _stamped(self, progress: _ProgressT) -> _ProgressT:
        with self._stamping:
            response = cast(Any, progress).response
            if self.stamp is not None and response is not None:
                response, self.stamp = self.stamp(response), None  # once: asking again must not move the clock
                progress = cast(Any, progress).model_copy(update={"response": response})
            if self.gate is None:
                return progress
            if self.decision is not None and response is not None:  # before the check: a hook may remove it
                response = response.model_copy(update={"decision": self.decision})
                progress = cast(Any, progress).model_copy(update={"response": response})
            return self.gate.held(progress)
