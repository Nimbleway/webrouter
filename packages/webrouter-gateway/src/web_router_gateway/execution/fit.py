"""Fit a call to the vendors its key may use: price it as asked, or without a hint none of them can honour.

A hint (:data:`~.constants.HINTS`) says how to work, so a call that allows it runs without one no usable vendor
takes, and reports it. Everything else a call sets narrows its results, so it is never left out: such a call is
refused, naming the option to change. The hold is priced from the request that is sent, never from the one asked for.
"""

from __future__ import annotations

import itertools
from collections.abc import Iterable, Iterator
from typing import Any, TypeAlias

from web_router import AsyncWebRouter
from web_router.exceptions import ConfigurationError, UnsupportedParameterError
from web_router_gateway.execution.constants import REQUESTS
from web_router_gateway.execution.dispatch import Call
from web_router_gateway.execution.errors import ExecutionError
from web_router_gateway.execution.grants import Grant
from web_router_gateway.execution.hold import Hold, estimate_call, plan_hold

Refusal: TypeAlias = ConfigurationError | ExecutionError
"""How pricing a call fails: no vendor serves it, or each that does has no known price or is past the key's cap."""


class Fit:
    """One call priced on one leased router, with all of its options or fewer.

    ``unpriced`` is the policy for a vendor with no known price.
    """

    def __init__(self, router: AsyncWebRouter, call: Call, grant: Grant, unpriced: str) -> None:
        self._router, self._call, self._grant, self._unpriced = router, call, grant, unpriced
        self._request = REQUESTS[call.method](**call.params)
        self.options = frozenset(self._request.specified_parameters())

    def priced(self, options: Iterable[str]) -> Hold | Refusal:
        """The first hold of this call with only ``options`` set, or why it cannot run."""
        unset: dict[str, Any] = dict.fromkeys(self.options.difference(options))
        request = self._request.model_copy(update=unset)
        try:
            return plan_hold(estimate_call(self._router, request, self._call.provider), self._grant, self._unpriced)
        except (ConfigurationError, ExecutionError) as refusal:
            return refusal

    def fitted(self) -> tuple[Hold, tuple[str, ...]]:
        """The call's first hold, and the hints left out to get it: as few as let a vendor serve the call.

        Raises:
            UnsupportedParameterError: no vendor takes the options that remain, naming those at fault.
            ExecutionError: each vendor that takes them has no known price or costs more than the key's cap; its
                ``fields`` name the options at fault, if any.
        """
        for dropped in _subsets(self.options & self._call.hints):
            kept = self.options.difference(dropped)
            priced = self.priced(kept)
            if isinstance(priced, Hold):
                return priced, dropped
            refusal = priced
        fields = tuple(sorted(self._at_fault(kept, type(refusal))))
        if isinstance(refusal, ExecutionError):
            refusal.blame(fields)
        elif fields:
            raise UnsupportedParameterError(self._call.provider, fields)
        raise refusal

    def _at_fault(self, options: frozenset[str], kind: type[Refusal]) -> frozenset[str]:
        """The ones of ``options`` that get the call refused with ``kind``; none if it is refused without them too.

        Each that is refused even alone, then of the rest each whose removal is enough, or all of them if none is.
        """

        def refused(some: Iterable[str]) -> bool:
            return isinstance(self.priced(some), kind)

        if refused(()) or not refused(options):
            return frozenset()
        alone = frozenset(name for name in options if refused((name,)))
        if alone:
            return alone | self._at_fault(options - alone, kind)
        return frozenset(name for name in options if not refused(options - {name})) or options


def _subsets(hints: Iterable[str]) -> Iterator[tuple[str, ...]]:
    """Every choice of ``hints`` to leave out, the fewest first, from none to all."""
    ordered = sorted(hints)
    return itertools.chain.from_iterable(itertools.combinations(ordered, size) for size in range(len(ordered) + 1))
