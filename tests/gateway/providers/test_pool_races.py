"""The pool under races: a rotation, another lease or a full pool landing between a read and a build."""

from __future__ import annotations

import threading

import pytest

from tests.gateway.providers.test_pool import Harness, Router, Secret
from web_router_gateway.providers import PoolFullError, PoolKey, Route


@pytest.fixture
def harness() -> Harness:
    return Harness()


def test_two_leases_racing_to_build_keep_one_router(harness: Harness) -> None:
    both = threading.Barrier(2)
    build = harness.build

    def slow_build(key: PoolKey, secret: Secret) -> Router:
        both.wait(5)
        return build(key, secret)

    harness.pool._build = slow_build
    got: list[Router] = []
    threads = [threading.Thread(target=lambda: got.append(harness.take(Route("s1")))) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(5)

    assert got[0] is got[1]
    assert len(harness.built) == 2
    assert harness.closed == [router for router in harness.built if router is not got[0]]


def test_a_router_built_across_a_rotation_is_not_pooled(harness: Harness) -> None:
    build = harness.build

    def rotating_build(key: PoolKey, secret: Secret) -> Router:
        if key.version == 0:
            harness.secrets["s1"] = "b"
            harness.pool.refresh("s1")
        return build(key, secret)

    harness.pool._build = rotating_build
    router = harness.take(Route("s1"))

    assert router.key.version == 1
    assert [r.key.version for r in harness.closed] == [0]


def test_a_read_from_before_a_rotation_does_not_undo_it(harness: Harness) -> None:
    reading, rotated = threading.Event(), threading.Event()
    resolve = harness.pool._resolve

    def slow_resolve(set_id: str) -> Secret:
        secret = resolve(set_id)
        if threading.current_thread() is not threading.main_thread() and not rotated.is_set():
            reading.set()
            rotated.wait(5)
        return secret

    first = harness.take(Route("s1"))
    harness.pool._resolve = slow_resolve
    got: list[Router] = []
    thread = threading.Thread(target=lambda: got.append(harness.take(Route("s1"))))
    thread.start()
    reading.wait(5)
    harness.secrets["s1"] = "b"
    harness.pool.refresh("s1")
    rotated.set()
    thread.join(5)

    assert got[0].key.version == 1
    assert harness.take(Route("s1")) is got[0]
    assert harness.closed == [first]


def test_a_lease_never_reuses_a_router_retired_after_its_read(harness: Harness) -> None:
    current = harness.pool._current

    def rotating_current(set_id: str) -> tuple[Secret, int]:
        read = current(set_id)
        if harness.secrets["s1"] == "a":
            harness.secrets["s1"] = "b"
            harness.pool.refresh("s1")
        return read

    with harness.pool.lease(Route("s1")) as old:
        harness.pool._current = rotating_current
        assert harness.take(Route("s1")) is not old
    assert harness.take(Route("s1")).key.version == 1


def test_a_router_being_built_holds_its_slot() -> None:
    harness = Harness(cap=1)
    building, done = threading.Event(), threading.Event()
    build = harness.build

    def slow_build(key: PoolKey, secret: Secret) -> Router:
        building.set()
        done.wait(5)
        return build(key, secret)

    harness.pool._build = slow_build
    thread = threading.Thread(target=harness.take, args=(Route("s1"),))
    thread.start()
    building.wait(5)
    harness.pool._build = build
    with pytest.raises(PoolFullError):
        harness.take(Route("s2"))
    done.set()
    thread.join(5)

    assert [router.key.set_id for router in harness.built] == ["s1"]
    assert harness.take(Route("s2")).key.set_id == "s2"


def test_a_failed_build_gives_its_slot_back() -> None:
    harness = Harness(cap=1)

    def failing_build(key: PoolKey, secret: Secret) -> Router:
        raise RuntimeError("vendor SDK refused")

    harness.pool._build = failing_build
    with pytest.raises(RuntimeError):
        harness.take(Route("s1"))
    harness.pool._build = harness.build

    assert harness.take(Route("s2")).key.set_id == "s2"
