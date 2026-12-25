"""Claim scope, retention, rotation and refusals before any paid work."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import timedelta

import pytest
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError

from tests.gateway.requests.conftest import BODY, KEY, OP, Provider, WallClock, new_id, principal, refused
from web_router_gateway.auth import Authenticator, KeyCache, Plane, Principal, create_virtual_key, rotate
from web_router_gateway.requests import (
    MIN_RETENTION,
    ClaimCode,
    ClaimError,
    ClaimStore,
    Timing,
    paid_call,
    read_status,
    retry,
)
from web_router_gateway.requests.digest import retry_key_hash
from web_router_gateway.requests.states import Scope


def _run(store: ClaimStore, provider: Provider, who: Principal | None = None, key: str = KEY, op: str = OP) -> None:
    asyncio.run(paid_call(store, who or principal(), op, key, BODY, new_id(), provider))


def test_a_retry_key_is_scoped_to_its_key_and_operation(store: ClaimStore, provider: Provider) -> None:
    _run(store, provider)
    _run(store, provider, op="extract")
    _run(store, provider, principal(kid="kidbbbbbbbbb"))
    assert len(provider.calls) == 3


@pytest.mark.parametrize("key", ["", "x" * 256, "has space", "naïve"])
def test_a_malformed_retry_key_is_refused(store: ClaimStore, key: str) -> None:
    assert refused(store, key=key).code is ClaimCode.INVALID_REQUEST


def test_completed_claims_are_kept_for_24_hours(store: ClaimStore, provider: Provider, clock: WallClock) -> None:
    _run(store, provider)
    clock.advance(MIN_RETENTION - timedelta(seconds=1))
    assert refused(store).code is ClaimCode.ALREADY_COMPLETED
    clock.advance(timedelta(seconds=2))
    _run(store, provider)  # past retention a reused key is a new request
    assert len(provider.calls) == 2


def test_retention_cannot_be_set_below_24_hours() -> None:
    with pytest.raises(ValueError, match="24 hours"):
        Timing(retention=MIN_RETENTION - timedelta(seconds=1))


def test_a_rotated_virtual_key_still_owns_its_claims(engine: Engine, store: ClaimStore, provider: Provider) -> None:
    old = Authenticator(Plane.DATA, KeyCache(engine)).authenticate(
        f"Bearer {create_virtual_key(engine, team='research').token}"
    )
    _run(store, provider, old)
    new = rotate(engine, Plane.DATA, old.kid, timedelta(0))
    assert new is not None
    rotated = Authenticator(Plane.DATA, KeyCache(engine)).authenticate(f"Bearer {new.token}")
    assert refused(store, rotated).code is ClaimCode.ALREADY_COMPLETED
    assert read_status(store, rotated, provider.calls[0]) is not None


def test_a_master_key_rotation_keeps_old_claims_verifiable(
    store: ClaimStore, make_store: Callable[..., ClaimStore], provider: Provider
) -> None:
    _run(store, provider)
    assert refused(make_store(b"new-master", b"test-master-key-one")).code is ClaimCode.ALREADY_COMPLETED
    # Without the old key the inputs cannot be compared, so nothing is sent.
    assert refused(make_store(b"new-master")).code is ClaimCode.STORE_UNAVAILABLE
    assert len(provider.calls) == 1


def test_status_is_shown_only_to_the_key_that_made_the_request(store: ClaimStore, provider: Provider) -> None:
    _run(store, provider)
    request_id = provider.calls[0]
    assert read_status(store, principal(), request_id) is not None
    assert read_status(store, principal(kid="kidbbbbbbbbb"), request_id) is None
    assert read_status(store, principal(team="other"), request_id) is not None  # the same key, since moved
    assert refused(store, principal(team="other")).code is ClaimCode.ALREADY_COMPLETED  # its retry gets its answer
    admin = Principal(Plane.ADMIN, principal().kid, "research", None, "ops", frozenset())
    assert read_status(store, admin, request_id) is None


def test_a_store_outage_refuses_before_dispatch(
    store: ClaimStore, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*_args: object) -> None:
        raise OperationalError("INSERT", {}, Exception("connection refused"))

    monkeypatch.setattr(store.engine, "begin", down)
    with pytest.raises(ClaimError) as caught:
        _run(store, provider)
    assert (caught.value.code, caught.value.status) == (ClaimCode.STORE_UNAVAILABLE, 503)
    assert "retry shortly" in caught.value.message and provider.calls == []


def test_only_a_virtual_key_may_claim(store: ClaimStore) -> None:
    admin = Principal(Plane.ADMIN, "kidaaaaaaaaa", None, None, "ops", frozenset())
    with pytest.raises(ValueError, match="virtual key"):
        store.claim(admin, OP, "k", BODY, new_id())


def test_a_stale_holder_cannot_finish_a_claim_it_lost(store: ClaimStore, clock: WallClock) -> None:
    stale = store.claim(principal(), OP, "k", BODY, new_id())
    clock.advance(timedelta(minutes=5))
    fresh = store.claim(principal(), OP, "k", BODY, new_id())
    assert fresh.request_id == stale.request_id
    assert not store.renew(stale) and not store.release(stale)
    store.dispatch(fresh)
    assert not store.complete(stale, 200) and not store.mark_uncertain(stale)
    assert not store.release(fresh)  # dispatched: the provider may already be charging
    assert store.complete(fresh, 200)
    assert not store.mark_uncertain(fresh) and not store.renew(fresh)
    with pytest.raises(ClaimError):
        store.dispatch(fresh)


def test_two_retries_cannot_both_take_over_one_claim(
    store: ClaimStore, clock: WallClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = store.claim(principal(), OP, "k", BODY, new_id())
    clock.advance(timedelta(minutes=5))
    scope = Scope(principal().kid, "research", OP, retry_key_hash("k"))
    with store.engine.connect() as connection:
        seen = retry._read(connection, scope)  # what a second retry read before the first took over
    assert store.claim(principal(), OP, "k", BODY, new_id()).request_id == first.request_id
    monkeypatch.setattr(retry, "_read", lambda *_args: seen)
    assert retry.resolve(store, scope, BODY) is None


def test_a_failed_dispatch_mark_frees_the_key(
    store: ClaimStore, provider: Provider, monkeypatch: pytest.MonkeyPatch
) -> None:
    def lost(_claim: object) -> None:
        raise ClaimError(ClaimCode.STORE_UNAVAILABLE)

    with monkeypatch.context() as patch:
        patch.setattr(store, "dispatch", lost)
        assert refused(store).code is ClaimCode.STORE_UNAVAILABLE
    _run(store, provider)
    assert len(provider.calls) == 1


def test_a_renewal_after_a_retry_read_keeps_the_call_in_progress(
    store: ClaimStore, clock: WallClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    holder = store.claim(principal(), OP, "k", BODY, new_id())
    store.dispatch(holder)
    clock.advance(timedelta(minutes=5))
    scope = Scope(principal().kid, "research", OP, retry_key_hash("k"))
    with store.engine.connect() as connection:
        seen = retry._read(connection, scope)  # what a retry read before the holder renewed
    assert store.renew(holder)
    monkeypatch.setattr(retry, "_read", lambda *_args: seen)
    assert retry.resolve(store, scope, BODY) is None
    monkeypatch.undo()
    assert refused(store, key="k").code is ClaimCode.IN_PROGRESS
