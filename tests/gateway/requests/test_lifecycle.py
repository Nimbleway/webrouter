"""A claim's life past the happy path: long calls, cancellation, operator reconcile and retention."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from datetime import timedelta

import pytest
from sqlalchemy import Engine, select

from tests.gateway.requests.conftest import BODY, MASTER, Provider, WallClock, new_id, principal
from web_router_gateway.requests import (
    MIN_RETENTION,
    ClaimCode,
    ClaimError,
    ClaimStore,
    RequestDigester,
    Timing,
    paid_call,
)
from web_router_gateway.storage.models import request_claim

OP = "search"


def _state(engine: Engine, request_id: str) -> str:
    with engine.connect() as connection:
        query = select(request_claim.c.state).where(request_claim.c.request_id == request_id)
        return str(connection.execute(query).scalar_one())


def _refused(store: ClaimStore, body: object = BODY) -> ClaimError:
    with pytest.raises(ClaimError) as caught:
        store.claim(principal(), OP, "retry-1", body, new_id())
    return caught.value


async def test_a_long_call_keeps_its_lease(engine: Engine, clock: WallClock) -> None:
    lease = timedelta(seconds=0.3)
    store = ClaimStore(engine, RequestDigester((MASTER,)), Timing(lease=lease), now=clock)
    seen: list[ClaimError] = []

    async def long_call(request_id: str) -> tuple[str, int]:
        for _ in range(3):
            clock.advance(lease * 2 / 3)
            await asyncio.sleep(0.2)  # the renewal runs every lease / 3 of real time
        seen.append(await asyncio.to_thread(_refused, store))
        return "done", 200

    assert await paid_call(store, principal(), OP, "retry-1", BODY, new_id(), long_call) == "done"
    assert [refusal.code for refusal in seen] == [ClaimCode.IN_PROGRESS]


async def test_cancelled_while_claiming_releases_the_claim(store: ClaimStore, provider: Provider) -> None:
    claim = store.claim

    def slow_claim(*args: object) -> object:
        time.sleep(0.2)
        return claim(*args)  # type: ignore[arg-type]

    store.claim = slow_claim  # type: ignore[method-assign]
    task = asyncio.create_task(paid_call(store, principal(), OP, "retry-1", BODY, new_id(), provider))
    await asyncio.sleep(0.05)
    task.cancel()
    await asyncio.sleep(0.01)
    task.cancel()  # a second cancellation must not skip the release
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.3)  # long enough for the worker thread's claim to land
    store.claim = claim  # type: ignore[method-assign]
    assert await paid_call(store, principal(), OP, "retry-1", BODY, new_id(), provider)
    assert len(provider.calls) == 1


def test_an_expired_dispatch_is_stored_as_uncertain(engine: Engine, store: ClaimStore, clock: WallClock) -> None:
    claim = store.claim(principal(), OP, "retry-1", BODY, new_id())
    store.dispatch(claim)
    clock.advance(timedelta(minutes=6))
    assert _refused(store).code is ClaimCode.OUTCOME_UNCERTAIN
    assert _state(engine, claim.request_id) == "uncertain"


def test_a_late_completion_resolves_an_uncertain_claim(store: ClaimStore, clock: WallClock) -> None:
    claim = store.claim(principal(), OP, "retry-1", BODY, new_id())
    store.dispatch(claim)
    clock.advance(timedelta(minutes=6))
    _refused(store)
    assert store.complete(claim, 200)
    assert _refused(store).code is ClaimCode.ALREADY_COMPLETED


def test_an_operator_reconciles_an_uncertain_claim(store: ClaimStore) -> None:
    claim = store.claim(principal(), OP, "retry-1", BODY, new_id())
    store.dispatch(claim)
    assert not store.reconcile(claim.request_id, 200)  # only an uncertain claim is the operator's
    assert store.mark_uncertain(claim)
    assert store.reconcile(claim.request_id, 502, "upstream_error")
    refusal = _refused(store)
    assert (refusal.code, refusal.original_id) == (ClaimCode.ALREADY_COMPLETED, claim.request_id)


def test_a_key_past_retention_takes_new_inputs(store: ClaimStore, clock: WallClock) -> None:
    claim = store.claim(principal(), OP, "retry-1", BODY, new_id())
    store.dispatch(claim)
    store.complete(claim, 200)
    clock.advance(MIN_RETENTION + timedelta(seconds=1))
    fresh = store.claim(principal(), OP, "retry-1", {"query": "other"}, new_id())
    assert fresh.request_id != claim.request_id and not fresh.resumed


def test_an_unknown_signing_key_is_not_retryable(make_store: Callable[..., ClaimStore]) -> None:
    make_store(b"retired-master-key").claim(principal(), OP, "retry-1", BODY, new_id())
    refusal = _refused(make_store())
    assert refusal.code is ClaimCode.STORE_UNAVAILABLE and refusal.headers() == []


def test_a_body_that_is_not_plain_json_is_refused(store: ClaimStore) -> None:
    assert _refused(store, {"score": float("nan")}).code is ClaimCode.INVALID_REQUEST
    assert _refused(store, {"when": object()}).code is ClaimCode.INVALID_REQUEST


def test_an_operation_name_must_fit_its_column(store: ClaimStore) -> None:
    for operation in ("", "x" * 33):
        with pytest.raises(ValueError):
            store.claim(principal(), operation, "retry-1", BODY, new_id())
