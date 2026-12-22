"""Run one paid call under its claim: claim, mark dispatched, call, record the outcome.

The claim and the dispatch mark are both written before the provider is called, so a crash at any
point leaves a row that says whether the call may have gone out. While the call runs its lease is
renewed, so a long call still reads as in progress. A call that raises :class:`NotSent` never
reached a provider, so its claim is released. Any other error, or a cancellation by a disconnect,
marks it uncertain: its charge is unknown and it is never sent again.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

from web_router_gateway.auth import Principal
from web_router_gateway.requests.errors import ClaimError, NotSent
from web_router_gateway.requests.states import Claim
from web_router_gateway.requests.store import ClaimStore

T = TypeVar("T")
# Renew every third of the lease, so one missed renewal still leaves it held.
RENEW_FRACTION = 3

log = logging.getLogger(__name__)
# Releases of claims made by cancelled requests, held so they are not collected before they run.
_cleanups: set[asyncio.Future[None]] = set()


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
    unverifiable. ``call`` raises :class:`NotSent` when it failed before contacting a provider.
    Without a retry key the call simply runs: there is no cross-request guarantee then.
    """
    if retry_key is None:
        result, _ = await call(request_id)
        return result
    claim = await _claim(store, principal, operation, retry_key, body, request_id)
    try:
        await asyncio.to_thread(store.dispatch, claim)
    except BaseException:
        # The provider was not called, even if the mark landed: release the claim so a retry can run.
        await _quietly(store.release, claim, marked=True)
        raise
    interval = store.timing.lease.total_seconds() / RENEW_FRACTION
    renewing = asyncio.create_task(renew_every(interval, store.renew, claim, what="a request claim's lease"))
    try:
        result, status = await call(claim.request_id)
    except NotSent:
        await _quietly(store.release, claim, marked=True)
        raise
    except BaseException:
        await _quietly(store.mark_uncertain, claim)
        raise
    finally:
        renewing.cancel()  # a late renewal is harmless: it only extends a dispatched claim's lease
    # The answer is in hand, and the shielded write lands even if this request is cancelled now. If
    # it fails, the claim stays dispatched and later reads as uncertain: a retry is blocked, not paid twice.
    await _quietly(store.complete, claim, status)
    return result


async def _claim(
    store: ClaimStore, principal: Principal, operation: str, retry_key: str, body: object, request_id: str
) -> Claim:
    """Claim in a worker thread; if the request is cancelled meanwhile, release what the thread claimed.

    The release runs in its own task, so a second cancellation of the request cannot skip it.
    """
    claiming = asyncio.ensure_future(asyncio.to_thread(store.claim, principal, operation, retry_key, body, request_id))
    try:
        return await asyncio.shield(claiming)
    except asyncio.CancelledError:
        cleanup = asyncio.ensure_future(_release_when_claimed(store, claiming))
        _cleanups.add(cleanup)
        cleanup.add_done_callback(_cleanups.discard)
        raise


async def _release_when_claimed(store: ClaimStore, claiming: asyncio.Future[Claim]) -> None:
    try:
        claim = await claiming
    except ClaimError:
        return  # refused: nothing was claimed
    except Exception:
        log.warning("could not tell whether a cancelled request claimed its retry key", exc_info=True)
        return
    await _quietly(store.release, claim)


async def renew_every(seconds: float, renew: Callable[..., bool | None], *args: object, what: str) -> None:
    """Every ``seconds``, run ``renew(*args)`` in a worker thread until it returns ``False`` or is cancelled.

    A failed renewal is logged and tried again next time; nothing is written before the first interval passes.
    """
    while True:
        await asyncio.sleep(seconds)
        try:
            if await asyncio.to_thread(renew, *args) is False:
                return  # taken over or finished: nothing left to hold
        except Exception:
            log.warning("could not renew %s", what, exc_info=True)


async def _quietly(step: Callable[..., object], *args: object, **kwargs: object) -> None:
    try:
        await asyncio.shield(asyncio.to_thread(step, *args, **kwargs))
    except Exception:
        log.warning("could not record a request claim's %s step", getattr(step, "__name__", "next"), exc_info=True)
