"""One paid call, start to finish: check the key, price and hold, claim the retry key, send, settle, answer.

The order is fixed. The grant refuses a method or a named backend first. A router is leased for the key's
credential set and the call is priced, under one frozen price snapshot and the key's ``admit`` hook, so only
backends the key may reach are priced. The worst case is held in every window the call draws on; a refusal or a
store that cannot be reached sends nothing. The retry key is then claimed, and the call is sent and settled under
its claim. A call that never reached its router gives its hold back; one that did is billed before it answers.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Engine

from web_router import AsyncWebRouter
from web_router.routing import PriceSnapshot, attempt_hooks, price_snapshot
from web_router.routing.candidates import REQUEST_OF
from web_router_gateway.auth import Principal
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.execution.dispatch import Call, Dispatched, Sent, dispatch
from web_router_gateway.execution.errors import ExecutionCode, ExecutionError
from web_router_gateway.execution.grants import Grant, grant_for
from web_router_gateway.execution.hold import Hold, plan_hold, reserve_hold
from web_router_gateway.execution.settlement import charged_micros, release_quietly
from web_router_gateway.providers import CredentialError, PoolClosedError, PoolFullError, Route, RouterPool
from web_router_gateway.requests import ClaimStore, paid_call

Prices = Callable[[], PriceSnapshot]
"""Where each call's frozen prices come from: the list prices by default."""
Grants = Callable[[Principal], Grant]
"""What each key may do: gateway.yaml's policy by default, until grants are stored per key."""


@dataclass(frozen=True)
class Executed:
    """A call that answered: the library's response and what it was charged, in micro-dollars."""

    response: Any
    charged_micros: int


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
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._config, self._pool, self._engine, self._claims = config, pool, engine, claims
        self._prices = prices
        self._grants = grants or functools.partial(grant_for, config)
        self._now = now or (lambda: datetime.now(UTC))

    async def run(self, principal: Principal, call: Call, *, request_id: str, retry_key: str | None = None) -> Executed:
        """Serve ``call`` for ``principal``, or raise :class:`ExecutionError` (or a claim's ``ClaimError``)."""
        grant = self._grants(principal)
        grant.check(call.method, call.provider)
        request = REQUEST_OF[call.method](**call.params)  # type: ignore[index]
        with self._lease(grant) as router, price_snapshot(self._prices()), attempt_hooks(admit=grant.admit):
            estimate = router.estimate(request, provider=call.provider)
            hold = plan_hold(estimate, grant, self._config.policy.default.unpriced)
            await self._reserve(principal, request_id, hold.micros)
            sent = Sent()
            send = functools.partial(self._send, principal, router, call, hold, sent, request_id)
            body = {"method": call.method, "provider": call.provider, "params": call.params}
            try:
                done: Dispatched = await paid_call(
                    self._claims, principal, call.method, retry_key, body, request_id, send
                )
            except BaseException:
                if not sent.started:
                    await asyncio.shield(asyncio.to_thread(release_quietly, self._engine, request_id))
                raise
        if done.response is None:
            raise ExecutionError(ExecutionCode.PROVIDER_ERROR)
        return Executed(done.response, charged_micros(done.settled.results))

    async def _reserve(self, principal: Principal, request_id: str, micros: int) -> None:
        """Hold ``micros``; a call cancelled mid-reserve waits for the hold to land, then gives it back."""
        args = (self._engine, self._config, principal, request_id, micros, self._now())
        reserving = asyncio.ensure_future(asyncio.to_thread(reserve_hold, *args))
        try:
            await asyncio.shield(reserving)
        except asyncio.CancelledError:
            await asyncio.shield(self._release_after(reserving, request_id))
            raise

    async def _release_after(self, reserving: asyncio.Future[None], request_id: str) -> None:
        try:
            await reserving
        except Exception:  # refused or a duplicate id: this call holds nothing, and another call's hold stays
            return
        await asyncio.to_thread(release_quietly, self._engine, request_id)

    async def _send(
        self,
        principal: Principal,
        router: AsyncWebRouter,
        call: Call,
        hold: Hold,
        sent: Sent,
        request_id: str,
        claimed: str,
    ) -> tuple[Dispatched, int]:
        """Settle this call's own hold; a resumed claim's earlier request never sent, so its hold is given back."""
        if claimed != request_id:
            await asyncio.shield(asyncio.to_thread(release_quietly, self._engine, claimed))
        return await dispatch(self._engine, principal, router, call, hold, sent, request_id)

    @contextmanager
    def _lease(self, grant: Grant) -> Iterator[AsyncWebRouter]:
        """A router for the grant's credential set; a pool that cannot give one refuses with 503."""
        with contextlib.ExitStack() as stack:
            try:
                router = stack.enter_context(self._pool.lease(Route(grant.credential_set)))
            except CredentialError as error:
                raise ExecutionError(ExecutionCode.CREDENTIALS_UNAVAILABLE) from error
            except (PoolFullError, PoolClosedError) as error:
                raise ExecutionError(ExecutionCode.GATEWAY_BUSY) from error
            yield router
