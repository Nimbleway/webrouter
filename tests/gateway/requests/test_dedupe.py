"""A retried paid call reaches the provider at most once: races, changed inputs, lost responses, crashes."""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest
from sqlalchemy import Engine, select

from tests.gateway.requests.conftest import BODY, LEASE, OP, Provider, WallClock, new_id, principal, refused
from web_router_gateway.requests import ClaimCode, ClaimError, ClaimState, ClaimStore, NotSent, paid_call, read_status
from web_router_gateway.storage.models import request_claim


async def _run(store: ClaimStore, provider: Provider, *, key: str | None = "retry-1", body: object = BODY) -> object:
    return await paid_call(store, principal(), OP, key, body, new_id(), provider)


async def test_racing_duplicates_reach_the_provider_once(store: ClaimStore) -> None:
    gate = asyncio.Event()
    calls: list[str] = []

    async def slow(request_id: str) -> tuple[str, int]:
        calls.append(request_id)
        await gate.wait()
        return "done", 200

    racers = [asyncio.create_task(paid_call(store, principal(), OP, "race", BODY, new_id(), slow)) for _ in range(8)]
    while not calls:
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.2)  # let every loser reach its answer
    gate.set()
    results = await asyncio.gather(*racers, return_exceptions=True)
    refusals = [r for r in results if isinstance(r, ClaimError)]
    assert len(calls) == 1 and results.count("done") == 1
    assert {r.code for r in refusals} == {ClaimCode.IN_PROGRESS} and len(refusals) == 7
    assert {r.original_id for r in refusals} == set(calls)
    assert all(r.headers() == [(b"retry-after", b"1")] for r in refusals)


def test_changed_inputs_are_refused_with_422(store: ClaimStore, provider: Provider) -> None:
    asyncio.run(_run(store, provider))
    refusal = refused(store, body={**BODY, "max_results": 6})
    assert (refusal.code, refusal.status) == (ClaimCode.CONFLICT, 422)
    assert len(provider.calls) == 1


def test_changed_inputs_win_over_in_flight(store: ClaimStore, provider: Provider) -> None:
    store.claim(principal(), OP, "retry-1", BODY, new_id())
    assert refused(store, body={"query": "other"}).code is ClaimCode.CONFLICT


def test_a_lost_response_is_not_paid_for_again_even_after_a_restart(
    store: ClaimStore, make_store: Callable[..., ClaimStore], provider: Provider
) -> None:
    asyncio.run(_run(store, provider))  # the provider answered; the client never saw it
    restarted = make_store()
    refusal = refused(restarted)
    assert (refusal.code, refusal.status) == (ClaimCode.ALREADY_COMPLETED, 409)
    assert refusal.body("r")["error"]["details"] == {  # type: ignore[index]
        "original_request_id": provider.calls[0],
        "status_url": f"/v1/requests/{provider.calls[0]}",
    }
    status = read_status(restarted, principal(), provider.calls[0])
    assert status is not None and (status.state, status.status_code) == (ClaimState.COMPLETED, 200)
    assert len(provider.calls) == 1


def test_a_crash_after_dispatch_blocks_every_retry(
    store: ClaimStore, make_store: Callable[..., ClaimStore], provider: Provider, clock: WallClock
) -> None:
    claim = store.claim(principal(), OP, "retry-1", BODY, new_id())
    store.dispatch(claim)  # then the process dies
    restarted = make_store()
    assert refused(restarted).code is ClaimCode.IN_PROGRESS  # its lease still runs
    clock.advance(LEASE)
    status = read_status(restarted, principal(), claim.request_id)
    assert status is not None and status.state is ClaimState.UNCERTAIN
    refusal = refused(restarted)
    assert (refusal.code, refusal.original_id) == (ClaimCode.OUTCOME_UNCERTAIN, claim.request_id)
    with restarted.engine.connect() as connection:
        query = select(request_claim.c.state).where(request_claim.c.request_id == claim.request_id)
        assert connection.execute(query).scalar_one() == "uncertain"  # stored, not only read as such
    clock.advance(LEASE * 1000)  # well past retention: only a completed claim frees its key
    assert refused(restarted).code is ClaimCode.OUTCOME_UNCERTAIN
    assert provider.calls == []


def test_a_crash_before_dispatch_resumes_the_same_claim(
    store: ClaimStore, make_store: Callable[..., ClaimStore], provider: Provider, clock: WallClock
) -> None:
    first = store.claim(principal(), OP, "retry-1", BODY, new_id())  # then the process dies
    clock.advance(LEASE)
    asyncio.run(_run(make_store(), provider))
    assert provider.calls == [first.request_id]
    with pytest.raises(ClaimError):
        store.dispatch(first)  # the old holder was fenced out


def test_a_failed_call_is_uncertain_not_retried(store: ClaimStore) -> None:
    async def broken(_request_id: str) -> tuple[str, int]:
        raise ConnectionResetError("lost mid-call")

    with pytest.raises(ConnectionResetError):
        asyncio.run(paid_call(store, principal(), OP, "retry-1", BODY, new_id(), broken))
    assert refused(store).code is ClaimCode.OUTCOME_UNCERTAIN


def test_a_call_that_never_reached_a_provider_frees_its_key(
    engine: Engine, store: ClaimStore, provider: Provider
) -> None:
    async def refused_locally(_request_id: str) -> tuple[str, int]:
        raise NotSent

    with pytest.raises(NotSent):
        asyncio.run(paid_call(store, principal(), OP, "retry-1", BODY, new_id(), refused_locally))
    with engine.connect() as connection:
        assert connection.execute(select(request_claim)).first() is None
    asyncio.run(_run(store, provider))
    assert len(provider.calls) == 1


def test_a_proven_pre_dispatch_failure_releases_the_claim(store: ClaimStore, provider: Provider) -> None:
    claim = store.claim(principal(), OP, "retry-1", BODY, new_id())
    assert store.release(claim)
    asyncio.run(_run(store, provider))
    assert len(provider.calls) == 1


def test_neither_inputs_nor_the_response_are_kept(engine: Engine, store: ClaimStore, provider: Provider) -> None:
    asyncio.run(_run(store, provider, key="SECRET-RETRY-KEY"))
    with engine.connect() as connection:
        rows = [dict(row) for row in connection.execute(select(request_claim)).mappings()]
    stored = repr(rows)
    assert len(rows) == 1
    for marker in ("ACME-ONLY-INPUT", "PROVIDER-ONLY-RESPONSE", "SECRET-RETRY-KEY"):
        assert marker not in stored


def test_without_a_retry_key_every_call_runs(store: ClaimStore, provider: Provider) -> None:
    asyncio.run(_run(store, provider, key=None))
    asyncio.run(_run(store, provider, key=None))
    assert len(provider.calls) == 2
