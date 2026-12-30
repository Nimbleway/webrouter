"""One paid call, start to finish: check the key, price and hold, claim the retry key, send, settle, answer.

The first attempt's hold comes before the claim, so a refusal sends nothing; each fallback holds its own as it
starts. While the call runs its holds are renewed, so orphan recovery leaves them alone. A call that never reached
its router gives its hold back; one that did is billed before it answers.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import Engine

from web_router import AsyncWebRouter
from web_router.routing import PriceSnapshot, attempt_hooks, price_snapshot
from web_router_gateway.auth import Principal
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.constants_providers import MSG_PROFILE_SECRET_REFUSED
from web_router_gateway.execution.attempt_holds import AttemptHolds, renew_holds
from web_router_gateway.execution.constants import HOLD_RENEW_SECONDS
from web_router_gateway.execution.dispatch import Call, Dispatched, Sent, dispatch
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.fit import Fit
from web_router_gateway.execution.grants import Grant, as_sent, grant_for
from web_router_gateway.execution.hold import grow_hold, reserve_hold
from web_router_gateway.execution.masking import masked
from web_router_gateway.execution.settlement import Settled, charged_micros, give_back_crashed, release_quietly
from web_router_gateway.periodic import every
from web_router_gateway.providers import CredentialError, PoolClosedError, PoolFullError, ProfileSecretError, RouterPool
from web_router_gateway.requests import ClaimError, ClaimStore, NotSent, paid_call

log = logging.getLogger(__name__)

Prices = Callable[[], PriceSnapshot]
"""Where each call's frozen prices come from: the list prices by default."""
Grants = Callable[[Principal], Grant]
"""What each key may do: gateway.yaml's policy by default, until grants are stored per key."""


@dataclass(frozen=True)
class Executed:
    """A call that answered: the library's response, its charge in micro-dollars and the hints it ran without."""

    response: Any
    charged_micros: int
    dropped: tuple[str, ...] = ()


class Executor:
    """Runs paid calls for authenticated keys over one router pool, budget ledger and retry-claim store."""

    def __init__(
        self,
        config: GatewayConfig,
        pool: RouterPool[AsyncWebRouter, Any],
        engine: Engine,
        claims: ClaimStore,
        *,
        prices: Prices = PriceSnapshot,
        grants: Grants | None = None,
    ) -> None:
        self._config, self._pool, self._engine, self._claims = config, pool, engine, claims
        self._prices = prices
        self._grants = grants or functools.partial(grant_for, config)

    async def run(self, principal: Principal, call: Call, *, request_id: str, retry_key: str | None = None) -> Executed:
        """Serve ``call`` for ``principal``, or raise :class:`ExecutionError` (or a claim's ``ClaimError``)."""
        grant = self._grants(principal)
        grant.check(call.method, call.provider)  # first: a key refused a method hears so, whatever it spelled
        call = replace(call, provider=as_sent(call.method, call.provider))
        async with self.lease(grant, call.provider) as router:
            fit = Fit(router, call, grant, self._config.policy.default.unpriced)
            hold, dropped = await in_thread(fit.fitted)  # off the loop: a refusal prices many sets of options
            await self._reserve(principal, request_id, hold.micros)
            reserve = functools.partial(reserve_hold, self._engine, self._config, principal)
            holds = AttemptHolds(hold, request_id, reserve, grant.admit, functools.partial(grow_hold, self._engine))
            renewing = asyncio.create_task(
                every(HOLD_RENEW_SECONDS, renew_holds, self._engine, holds, what="renew a call's budget holds")
            )
            sent = Sent(grant.credential_set)
            send = functools.partial(self._send, principal, router, call.without(dropped), holds, sent, request_id)
            body = call.inputs()  # as asked, so a retry matches whatever was left out
            try:
                done: Dispatched = await paid_call(
                    self._claims, principal, call.method, retry_key, body, request_id, send
                )
            except NotSent as error:  # failed before sending: the claim is freed, and the cause is the answer
                await self._give_back(request_id)
                raise cast(BaseException, error.__cause__) from None
            except BaseException:
                if not sent.started:
                    await self._give_back(request_id)
                raise
            finally:
                renewing.cancel()  # renewal runs until here; a late one moves only a hold still held
        if sent.refused is not None:
            await self._give_back(request_id)
            raise sent.refused
        if done.response is None:
            raise holds.refused or ExecutionError(ExecutionCode.VENDOR_ERROR)
        answer = await outliving_cancels(asyncio.to_thread(masked, done.response, router))  # off the loop: it is large
        return Executed(answer, charged_micros(done.settled.results, holds.hold.flat_micros), dropped)

    async def _reserve(self, principal: Principal, request_id: str, micros: int) -> None:
        """Hold ``micros``; a call cancelled mid-reserve waits for the hold to land, then gives it back."""
        args = (self._engine, self._config, principal, request_id, micros, datetime.now(UTC))
        reserving = asyncio.ensure_future(asyncio.to_thread(reserve_hold, *args))
        try:
            await asyncio.shield(reserving)
        except asyncio.CancelledError:
            await asyncio.shield(self._release_after(reserving, request_id))
            raise

    async def _give_back(self, request_id: str) -> None:
        """Give back the hold of a call that sent nothing, even if the request is cancelled meanwhile."""
        await asyncio.shield(asyncio.to_thread(release_quietly, self._engine, request_id))

    async def _release_after(self, reserving: asyncio.Future[None], request_id: str) -> None:
        try:
            await reserving
        except Exception as error:
            if isinstance(error, ExecutionError) and error.code is not ExecutionCode.BUDGET_STORE_UNAVAILABLE:
                return  # refused or a duplicate id: this call holds nothing, and another call's hold stays
            log.exception("a cancelled call's hold may have landed; orphan recovery charges it at its estimate")
            return
        await asyncio.to_thread(release_quietly, self._engine, request_id)

    async def _send(
        self,
        principal: Principal,
        router: AsyncWebRouter,
        call: Call,
        holds: AttemptHolds,
        sent: Sent,
        request_id: str,
        claimed: str,
    ) -> tuple[Dispatched, int]:
        """Settle this call's own hold; a resumed claim's earlier request never sent, so its hold is given back.

        If that request was billed after all, the claim completes and nothing is sent; if the store cannot say,
        :class:`NotSent` frees the retry key.
        """
        if claimed != request_id:
            try:
                await asyncio.shield(asyncio.to_thread(give_back_crashed, self._engine, claimed))
            except ClaimError as error:
                sent.refused = error
                return Dispatched(None, Settled(call.method, None, (), 0, 0)), error.status
            except ExecutionError as error:
                raise NotSent from error
        limit = self._config.timeouts.call_seconds
        return await dispatch(self._engine, principal, router, call, holds, sent, request_id, limit)

    @asynccontextmanager
    async def lease(self, grant: Grant, provider: str | None = None) -> AsyncIterator[AsyncWebRouter]:
        """A router for the grant's credential set, priced and admitted for this call; 503 when the pool has none."""
        async with contextlib.AsyncExitStack() as stack:
            try:
                router = await stack.enter_async_context(self._pool.lease_async(grant.route(provider)))
            except ProfileSecretError as error:
                log.warning("routing profile %s cannot be used: %s", error.profile_id, error)
                raise ExecutionError(
                    ExecutionCode.CREDENTIALS_UNAVAILABLE, message=MSG_PROFILE_SECRET_REFUSED
                ) from error
            except CredentialError as error:
                log.warning("credential set %s cannot be used: check its credentials and secrets", grant.credential_set)
                raise ExecutionError(ExecutionCode.CREDENTIALS_UNAVAILABLE) from error
            except (PoolFullError, PoolClosedError) as error:
                raise ExecutionError(ExecutionCode.GATEWAY_BUSY) from error
            with price_snapshot(self._prices()), attempt_hooks(admit=grant.admit):
                yield router


async def in_thread(function: Callable[..., Any], *args: Any) -> Any:
    """``function``'s result from a worker thread. A cancel waits for it, so a lease it uses ends after it.

    Only the event loop's own shutdown does not wait.
    """
    running = asyncio.ensure_future(asyncio.to_thread(function, *args))
    try:
        await asyncio.wait({running})
    except asyncio.CancelledError:
        await outliving_cancels(asyncio.wait({running}))
        running.exception()  # read, so asyncio does not log a refusal the cancelled call no longer needs
        raise
    return running.result()


async def outliving_cancels(work: Awaitable[Any]) -> Any:
    """``work``'s result, however many cancels land meanwhile: a call charged by then keeps its answer at a stop."""
    running = asyncio.ensure_future(work)
    while not running.done():
        try:
            await asyncio.shield(running)
        except asyncio.CancelledError:
            cast(asyncio.Task[Any], asyncio.current_task()).uncancel()
    return running.result()
