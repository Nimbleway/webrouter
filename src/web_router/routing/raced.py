"""The backend requests a racing attempt starts, metered for :mod:`.attempt_hooks`' ``on_result``.

``max`` is one attempt, ``extract:max``, that starts several members' requests, each billed by its backend. With
an ``on_result`` in force, each one started is reported in that attempt's place, charged the cost its response
stated, else its list-price estimate; one still running when the call ends, at its estimate. A member refused,
or one a hedge never started, is not reported. With no hooks in force, nothing here runs.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Coroutine
from typing import Any, TypeVar

from web_router.routing.attempt_hooks import hooked
from web_router.routing.attempts import Attempt
from web_router.routing.budget_hooks import LEDGERS
from web_router.routing.ledger import Ledger
from web_router.routing.ledger_settle import _Raced
from web_router.routing.pricing import attempt_cost
from web_router.routing.record import error_code
from web_router.types import ExtractRequest, ExtractResponse

_In = TypeVar("_In")


def raced(
    name: str, request: ExtractRequest, call: Callable[[_In], ExtractResponse]
) -> Callable[[_In], ExtractResponse]:
    """``call``, member ``name``'s extract, metered under the call in force, if hooks are; else ``call`` itself."""
    ledger = _ledger()
    if ledger is None:
        return call
    one = _started(ledger, name, request)  # now, as it is handed to its thread: the call may end before it runs

    def metered(arg: _In) -> ExtractResponse:
        try:
            response = call(arg)
        except BaseException as exc:
            ledger.raced_end(one, None, error_code(exc))
            raise
        ledger.raced_end(one, response.cost_usd, None)
        return response

    return metered


def araced(
    name: str, request: ExtractRequest, call: Callable[[_In], Coroutine[Any, Any, ExtractResponse]]
) -> Callable[[_In], Coroutine[Any, Any, ExtractResponse]]:
    """:func:`raced` for a member's ``aextract``; a member cancelled once started is reported too."""
    ledger = _ledger()
    if ledger is None:
        return call
    one = _started(ledger, name, request)

    async def metered(arg: _In) -> ExtractResponse:
        try:
            response = await call(arg)
        except BaseException as exc:
            ledger.raced_end(one, None, error_code(exc))
            raise
        ledger.raced_end(one, response.cost_usd, None)
        return response

    return metered


def _ledger() -> Ledger | None:
    """The innermost call's ledger, when hooks are in force."""
    held = LEDGERS.get()
    return held[-1] if held and hooked() else None


def _started(ledger: Ledger, name: str, request: ExtractRequest) -> _Raced:
    attempt = Attempt(tool="extract", provider=name, request=request)
    one = _Raced(attempt, attempt_cost(attempt, ledger.snapshot), time.monotonic())
    ledger.race(one)
    return one
