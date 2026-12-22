"""A claim's life past the happy path: long calls, cancellation, takeover and retention."""

from __future__ import annotations

import asyncio
import threading
import time
from collections.abc import Callable
from datetime import timedelta

import pytest
from alembic import command
from sqlalchemy import Engine, inspect
from sqlalchemy.exc import OperationalError

from tests.gateway.requests.conftest import BODY, LEASE, MASTER, OP, Provider, WallClock, new_id, principal, refused
from web_router_gateway.requests import (
    MIN_RETENTION,
    Claim,
    ClaimCode,
    ClaimError,
    ClaimStore,
    RequestDigester,
    Timing,
    paid_call,
)
from web_router_gateway.storage.migrate import alembic_config


async def test_a_long_call_keeps_its_lease(engine: Engine, clock: WallClock) -> None:
    lease = timedelta(seconds=0.3)
    store = ClaimStore(engine, RequestDigester((MASTER,)), Timing(lease=lease), now=clock)
    seen: list[ClaimError] = []

    async def long_call(request_id: str) -> tuple[str, int]:
        for _ in range(3):
            clock.advance(lease * 2 / 3)
            await asyncio.sleep(0.2)  # the renewal runs every lease / 3 of real time
        seen.append(await asyncio.to_thread(refused, store))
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


async def test_cancelled_after_the_dispatch_mark_landed_releases_the_claim(
    store: ClaimStore, provider: Provider
) -> None:
    dispatch, marked, resume = store.dispatch, threading.Event(), threading.Event()

    def mark_then_stall(claim: Claim) -> None:
        dispatch(claim)
        marked.set()
        resume.wait(5)

    store.dispatch = mark_then_stall  # type: ignore[method-assign]
    task = asyncio.create_task(paid_call(store, principal(), OP, "retry-1", BODY, new_id(), provider))
    await asyncio.to_thread(marked.wait, 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    resume.set()
    store.dispatch = dispatch  # type: ignore[method-assign]
    assert await paid_call(store, principal(), OP, "retry-1", BODY, new_id(), provider)
    assert len(provider.calls) == 1  # the cancelled request never reached the provider


async def test_cancelled_after_the_call_returned_still_completes(store: ClaimStore, provider: Provider) -> None:
    async def answer_then_cancel(request_id: str) -> tuple[dict[str, str], int]:
        task.cancel()  # lands at the next await in paid_call
        return await provider(request_id)

    task = asyncio.create_task(paid_call(store, principal(), OP, "retry-1", BODY, new_id(), answer_then_cancel))
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.sleep(0.3)  # the shielded completion finishes in its thread
    assert (await asyncio.to_thread(refused, store)).code is ClaimCode.ALREADY_COMPLETED


def test_a_failed_completion_write_still_returns_the_answer(
    store: ClaimStore, provider: Provider, clock: WallClock
) -> None:
    def down(*_args: object) -> bool:
        raise OperationalError("UPDATE", {}, Exception("connection reset"))

    complete, store.complete = store.complete, down  # type: ignore[method-assign]
    answer = asyncio.run(paid_call(store, principal(), OP, "retry-1", BODY, new_id(), provider))
    assert answer == {"answer": "PROVIDER-ONLY-RESPONSE"}
    store.complete = complete  # type: ignore[method-assign]
    assert refused(store).code is ClaimCode.IN_PROGRESS
    clock.advance(LEASE)
    assert refused(store).code is ClaimCode.OUTCOME_UNCERTAIN
    assert len(provider.calls) == 1


async def test_cancelled_during_the_call_marks_the_claim_uncertain(store: ClaimStore) -> None:
    started = asyncio.Event()

    async def hangs(_request_id: str) -> tuple[str, int]:
        started.set()
        await asyncio.Event().wait()  # the client disconnects while the provider works
        return "never", 200

    task = asyncio.create_task(paid_call(store, principal(), OP, "retry-1", BODY, new_id(), hangs))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (await asyncio.to_thread(refused, store)).code is ClaimCode.OUTCOME_UNCERTAIN


def test_a_late_completion_resolves_an_uncertain_claim(store: ClaimStore, clock: WallClock) -> None:
    claim = store.claim(principal(), OP, "retry-1", BODY, new_id())
    store.dispatch(claim)
    clock.advance(timedelta(minutes=6))
    refused(store)
    assert store.complete(claim, 200)
    assert refused(store).code is ClaimCode.ALREADY_COMPLETED


def test_a_key_past_retention_takes_new_inputs(store: ClaimStore, clock: WallClock) -> None:
    claim = store.claim(principal(), OP, "retry-1", BODY, new_id())
    store.dispatch(claim)
    store.complete(claim, 200)
    clock.advance(MIN_RETENTION + timedelta(seconds=1))
    fresh = store.claim(principal(), OP, "retry-1", {"query": "other"}, new_id())
    assert fresh.request_id != claim.request_id


def test_an_unknown_signing_key_is_not_retryable(make_store: Callable[..., ClaimStore]) -> None:
    make_store(b"retired-master-key").claim(principal(), OP, "retry-1", BODY, new_id())
    refusal = refused(make_store())
    assert refusal.code is ClaimCode.STORE_UNAVAILABLE and refusal.headers() == []
    assert "retry shortly" not in refusal.message and "will not succeed" in refusal.body("r")["error"]["message"]  # type: ignore[index]


def test_a_body_that_is_not_plain_json_is_refused(store: ClaimStore) -> None:
    assert refused(store, body={"score": float("nan")}).code is ClaimCode.INVALID_REQUEST
    assert refused(store, body={"when": object()}).code is ClaimCode.INVALID_REQUEST
    assert refused(store, body={"text": "\ud800"}).code is ClaimCode.INVALID_REQUEST  # a lone surrogate


def test_an_operation_name_must_fit_its_column(store: ClaimStore) -> None:
    for operation in ("", "x" * 33):
        with pytest.raises(ValueError):
            store.claim(principal(), operation, "retry-1", BODY, new_id())


def test_undoing_the_claims_migration_stamps_the_schema_back(engine: Engine) -> None:
    with engine.begin() as connection:
        command.downgrade(alembic_config(connection), "0004")
    with engine.connect() as connection:
        version = connection.exec_driver_sql("SELECT schema_version FROM meta").scalar_one()
        assert (version, inspect(connection).has_table("request_claim")) == (4, False)
