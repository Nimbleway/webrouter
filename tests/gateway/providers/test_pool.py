"""The pool's bookkeeping: one router per set version and route, drained before it closes, capped, race-safe."""

from __future__ import annotations

import threading
from dataclasses import dataclass

import pytest

from web_router_gateway.providers import CredentialError, PoolFullError, PoolKey, Route, RouterPool


@dataclass(frozen=True)
class Secret:
    fingerprint: str


@dataclass(frozen=True)
class Router:
    key: PoolKey
    serial: int


class Harness:
    """Secrets to rotate, and a record of every router built and closed."""

    def __init__(self, cap: int = 64) -> None:
        self.secrets = {"s1": "a", "s2": "a"}
        self.built: list[Router] = []
        self.closed: list[Router] = []
        self.resolved: list[str] = []
        self.pool: RouterPool[Router, Secret] = RouterPool(self.resolve, self.build, self.closed.append, cap=cap)

    def resolve(self, set_id: str) -> Secret:
        self.resolved.append(set_id)
        if set_id not in self.secrets:
            raise CredentialError(f"unknown {set_id}")
        return Secret(self.secrets[set_id])

    def build(self, key: PoolKey, _: Secret) -> Router:
        router = Router(key, len(self.built))
        self.built.append(router)
        return router

    def take(self, route: Route) -> Router:
        with self.pool.lease(route) as router:
            return router


@pytest.fixture
def harness() -> Harness:
    return Harness()


def test_a_route_reuses_its_router(harness: Harness) -> None:
    first = harness.take(Route("s1"))

    assert harness.take(Route("s1")) is first
    assert len(harness.built) == 1
    assert first.key == PoolKey("s1", None, "auto", 0)


@pytest.mark.parametrize("other", [Route("s2"), Route("s1", lane="live"), Route("s1", profile="p")])
def test_each_dimension_gets_its_own_router(harness: Harness, other: Route) -> None:
    assert harness.take(other) is not harness.take(Route("s1"))


def test_a_rotation_keeps_calls_in_flight_on_their_router(harness: Harness) -> None:
    with harness.pool.lease(Route("s1")) as old:
        harness.secrets["s1"] = "b"
        drained = harness.pool.refresh("s1")
        new = harness.take(Route("s1"))

        assert new.key.version == 1
        assert new is not old
        assert not drained.is_set()
        assert harness.closed == []
    assert drained.is_set()
    assert harness.closed == [old]
    assert harness.take(Route("s2")).key.version == 0


def test_a_lease_sees_a_rotation_without_a_refresh(harness: Harness) -> None:
    old = harness.take(Route("s1"))
    harness.secrets["s1"] = "b"

    assert harness.take(Route("s1")).key.version == 1
    assert harness.closed == [old]


def test_a_refresh_with_nothing_changed_is_already_drained(harness: Harness) -> None:
    harness.take(Route("s1"))

    assert harness.pool.refresh("s1").is_set()
    assert harness.pool.refresh("s2").is_set()
    assert harness.closed == []


def test_a_route_refused_by_check_reads_no_secret() -> None:
    harness = Harness()

    def refuse(route: Route) -> None:
        raise CredentialError("refused")

    pool = RouterPool(harness.resolve, harness.build, harness.closed.append, check=refuse)
    with pytest.raises(CredentialError), pool.lease(Route("s1")):
        pass
    assert harness.resolved == []


def test_a_set_that_cannot_resolve_builds_nothing(harness: Harness) -> None:
    with pytest.raises(CredentialError), harness.pool.lease(Route("nope")):
        pass
    assert harness.built == []


def test_a_full_pool_closes_its_least_recently_used_idle_router() -> None:
    harness = Harness(cap=2)
    first, second = harness.take(Route("s1")), harness.take(Route("s2"))
    harness.take(Route("s1"))  # first is now the more recent

    harness.take(Route("s1", lane="live"))

    assert harness.closed == [second]
    assert harness.take(Route("s1")) is first
    assert len(harness.pool) == 2


def test_a_full_pool_of_leased_routers_refuses_a_new_one() -> None:
    harness = Harness(cap=1)
    with harness.pool.lease(Route("s1")), pytest.raises(PoolFullError, match="1 pooled"):
        harness.take(Route("s2"))
    assert len(harness.built) == 1


def test_close_waits_for_leases(harness: Harness) -> None:
    idle = harness.take(Route("s2"))
    with harness.pool.lease(Route("s1")) as leased:
        harness.pool.close()
        assert harness.closed == [idle]
    assert harness.closed == [idle, leased]
    assert len(harness.pool) == 0


def test_leases_racing_for_one_route_build_one_router(harness: Harness) -> None:
    building, go = threading.Event(), threading.Event()
    build = harness.build

    def slow_build(key: PoolKey, secret: Secret) -> Router:
        building.set()
        go.wait(5)
        return build(key, secret)

    harness.pool._build = slow_build
    got: list[Router] = []
    first = threading.Thread(target=lambda: got.append(harness.take(Route("s1"))))
    first.start()
    building.wait(5)
    second = threading.Thread(target=lambda: got.append(harness.take(Route("s1"))))
    second.start()
    go.set()
    for thread in (first, second):
        thread.join(5)

    assert got == [harness.built[0], harness.built[0]]
    assert harness.closed == []


def test_a_failed_build_pools_nothing() -> None:
    harness = Harness(cap=1)

    def failing_build(key: PoolKey, secret: Secret) -> Router:
        raise RuntimeError("vendor SDK refused")

    harness.pool._build = failing_build
    with pytest.raises(RuntimeError):
        harness.take(Route("s1"))
    harness.pool._build = harness.build

    assert harness.take(Route("s2")).key.set_id == "s2"
