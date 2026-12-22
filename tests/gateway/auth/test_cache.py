"""Revocation reaches a warm cache within a second; cached access is revalidated against SQL when it expires."""

from __future__ import annotations

import time
from datetime import timedelta

import pytest
from sqlalchemy import Engine

from tests.gateway.auth.conftest import Clock, bearer, break_sql
from web_router_gateway.auth import (
    AuthCode,
    Authenticator,
    AuthError,
    KeyCache,
    Plane,
    create_virtual_key,
    generate,
    rotate,
    set_off,
)
from web_router_gateway.auth import records as records_module


def _code(auth: Authenticator, token: str) -> AuthCode | None:
    """Asked as the middleware asks: the answer that needs no SQL first, and SQL only when there is none."""
    try:
        if auth.authenticate_cached(bearer(token)) is None:
            auth.authenticate(bearer(token))
    except AuthError as refusal:
        return refusal.code
    return None


def test_a_key_disabled_by_another_process_is_refused_within_one_second(
    engine: Engine, data_auth: Authenticator, clock: Clock
) -> None:
    new = create_virtual_key(engine, team="t")
    assert _code(data_auth, new.token) is None  # now cached for 30 seconds
    set_off(engine, Plane.DATA, new.kid, off=True)  # no call into this cache: as if another process did it
    clock.now += 0.5
    assert _code(data_auth, new.token) is None  # the version is checked at most once a second
    clock.now += 0.5
    assert _code(data_auth, new.token) is AuthCode.KEY_DISABLED


def test_revocation_within_one_second_on_the_real_clock(engine: Engine) -> None:
    auth = Authenticator(Plane.DATA, KeyCache(engine))
    new = create_virtual_key(engine, team="t")
    assert _code(auth, new.token) is None
    set_off(engine, Plane.DATA, new.kid, off=True)
    revoked_at = time.monotonic()
    while _code(auth, new.token) is None:
        assert time.monotonic() - revoked_at < 1.0, "a disabled key was still accepted after one second"
        time.sleep(0.02)


def test_a_rotated_out_secret_stops_once_its_grace_is_gone(
    engine: Engine, data_auth: Authenticator, clock: Clock
) -> None:
    old = create_virtual_key(engine, team="t")
    assert _code(data_auth, old.token) is None
    rotate(engine, Plane.DATA, old.kid, timedelta(0))
    clock.now += 1
    assert _code(data_auth, old.token) is AuthCode.INVALID_KEY


def test_a_new_key_works_within_a_second_of_a_cached_miss(
    engine: Engine, cache: KeyCache, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    auth = Authenticator(Plane.DATA, cache)
    probe = generate(Plane.DATA)
    assert _code(auth, probe.token) is AuthCode.INVALID_KEY  # this kid is now remembered as unknown
    monkeypatch.setattr(records_module, "generate", lambda plane, kid=None: probe)
    create_virtual_key(engine, team="t")  # the same kid now exists
    clock.now += 1
    assert _code(auth, probe.token) is None


def test_cached_access_outlives_a_failed_version_check_but_not_its_ttl(
    engine: Engine, data_auth: Authenticator, clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    new = create_virtual_key(engine, team="t")
    assert _code(data_auth, new.token) is None
    break_sql(monkeypatch)
    clock.now += 29
    assert _code(data_auth, new.token) is None
    clock.now += 1
    assert _code(data_auth, new.token) is AuthCode.NOT_READY


def test_a_cold_key_with_sql_down_is_not_ready(data_auth: Authenticator, monkeypatch: pytest.MonkeyPatch) -> None:
    break_sql(monkeypatch)
    assert _code(data_auth, generate(Plane.DATA).token) is AuthCode.NOT_READY


def test_a_read_that_raced_a_revocation_is_not_kept(engine: Engine, cache: KeyCache, clock: Clock) -> None:
    new = create_virtual_key(engine, team="t")
    real_load = records_module.load

    def load_then_revoke(connection: object, plane: Plane, kid: str) -> object:
        row = real_load(connection, plane, kid)  # type: ignore[arg-type]
        cache.clear()  # a version change lands while this read is in flight
        return row

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(records_module, "load", load_then_revoke)
        assert cache.get(Plane.DATA, new.kid) is not None
    set_off(engine, Plane.DATA, new.kid, off=True)
    record = cache.get(Plane.DATA, new.kid)
    assert record is not None and record.off_at is not None


def test_the_cache_holds_at_most_max_entries(engine: Engine, clock: Clock) -> None:
    cache = KeyCache(engine, max_entries=2, clock=clock)
    first, second, third = (create_virtual_key(engine, team="t") for _ in range(3))
    for key in (first, second, third):
        cache.get(Plane.DATA, key.kid)
    set_off(engine, Plane.DATA, first.kid, off=True)
    set_off(engine, Plane.DATA, third.kid, off=True)
    # The clock stands still, so no version check runs: what stayed cached answers from memory.
    assert cache.get(Plane.DATA, first.kid).off_at is not None  # type: ignore[union-attr]  # evicted, read again
    assert cache.get(Plane.DATA, third.kid).off_at is None  # type: ignore[union-attr]  # still cached


def test_a_flood_of_unknown_kids_never_evicts_a_real_key(engine: Engine, clock: Clock) -> None:
    cache = KeyCache(engine, max_entries=2, clock=clock)
    real = create_virtual_key(engine, team="t")
    cache.get(Plane.DATA, real.kid)
    for _ in range(5):
        assert cache.get(Plane.DATA, generate(Plane.DATA).kid) is None
    set_off(engine, Plane.DATA, real.kid, off=True)
    assert cache.get(Plane.DATA, real.kid).off_at is None  # type: ignore[union-attr]  # still cached


def test_an_entry_answers_without_sql_only_while_unexpired_and_version_checked(
    engine: Engine, cache: KeyCache, clock: Clock
) -> None:
    new = create_virtual_key(engine, team="t")
    assert cache.fresh(Plane.DATA, new.kid) is None  # never read
    cache.get(Plane.DATA, new.kid)
    assert cache.fresh(Plane.DATA, new.kid) is not None and not cache.version_due()
    clock.now += 1
    assert cache.fresh(Plane.DATA, new.kid) is None and cache.version_due()  # the version check is due
    cache.check_version()
    assert cache.fresh(Plane.DATA, new.kid) is not None and not cache.version_due()
    clock.now += 28.5
    cache.get(Plane.DATA, new.kid)  # still cached; this runs the version check
    clock.now += 0.5
    assert cache.fresh(Plane.DATA, new.kid) is None  # checked half a second ago, but the 30 seconds are up
