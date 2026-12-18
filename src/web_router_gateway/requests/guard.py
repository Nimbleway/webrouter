"""Run one paid call under its claim: claim, mark dispatched, call, record the outcome.

The claim and the dispatch mark are both written before the provider is called, so a crash at any
point leaves a row that says whether the call may have gone out. A call that raises, or is cancelled
by a disconnect, is marked uncertain: its charge is unknown and it is never sent again.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

from web_router_gateway.auth import Principal
from web_router_gateway.requests.store import ClaimStore

T = TypeVar("T")

log = logging.getLogger(__name__)


async def paid_call(
    store: ClaimStore,
    principal: Principal,
    operation: str,
    retry_key: str | None,
    body: object,
    request_id: str,
    call: Callable[[str], Awaitable[tuple[T, int]]],
) -> T:
    """Call ``call(request_id)`` at most once per retry key; it returns its result and HTTP status.

    Raises :class:`ClaimError` instead of calling when the key is held, used, uncertain or
    unverifiable. Without a retry key the call simply runs: there is no cross-request guarantee then.
    """
    if retry_key is None:
        result, _ = await call(request_id)
        return result
    claim = await asyncio.to_thread(store.claim, principal, operation, retry_key, body, request_id)
    try:
        await asyncio.to_thread(store.dispatch, claim)
    except BaseException:
        # Not dispatched: release the claim if this holder still has it, so a retry can run.
        await _quietly(store.release, claim)
        raise
    try:
        result, status = await call(claim.request_id)
    except BaseException:
        await _quietly(store.mark_uncertain, claim)
        raise
    # The answer is in hand: a failure to record it must not lose it. The claim stays dispatched,
    # so after its lease it reads as uncertain, which blocks a retry rather than paying twice.
    await _quietly(store.complete, claim, status)
    return result


async def _quietly(step: Callable[..., object], *args: object) -> None:
    try:
        await asyncio.shield(asyncio.to_thread(step, *args))
    except Exception:
        log.warning("could not record a request claim's %s step", getattr(step, "__name__", "next"), exc_info=True)
