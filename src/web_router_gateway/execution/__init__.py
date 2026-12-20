"""The paid-call pipeline: a key's grant, an immutable price, a hold, the retry claim, dispatch and settlement.

:class:`Executor` serves one :class:`Call` for an authenticated key. A method or named backend outside the key's
:class:`Grant` is refused with 403 before anything is priced; every candidate and every attempt, fallbacks
included, is checked against the grant again before it is sent. The call is priced under one frozen price
snapshot and its worst case held in every budget window it draws on, or refused with 402, 429 or 503 before any
provider is called. It then runs under its retry claim, and its spend, attempts and outbox row are committed in
one transaction before it answers. Failures raise :class:`ExecutionError`.
"""

from __future__ import annotations

from web_router_gateway.execution.dispatch import Call
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.grants import Grant, grant_for
from web_router_gateway.execution.pipeline import Executed, Executor, Grants, Prices

__all__ = ["Call", "Executed", "ExecutionCode", "ExecutionError", "Executor", "Grant", "Grants", "Prices", "grant_for"]
