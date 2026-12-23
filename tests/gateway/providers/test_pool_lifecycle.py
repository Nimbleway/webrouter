"""The pool's lifecycle: rotations during a read, async leases, a closed pool, and a router that fails to close."""

from __future__ import annotations

import threading

import pytest

from tests.gateway.providers.test_pool import Harness, Router, Secret
from web_router_gateway.providers import CredentialError, PoolClosedError, PoolKey, Route, RouterPool


@pytest.fixture
def harness() -> Harness:
    return Harness()


def test_a_drain_survives_a_second_rotation(harness: Harness) -> None:
    with harness.pool.lease(Route("s1")) as old:
        harness.secrets["s1"] = "b"
        first = harness.pool.refresh("s1")
        harness.secrets["s1"] = "c"
        second = harness.pool.refresh("s1")
        assert not first.is_set()
        assert not second.is_set()

    assert first.is_set()
    assert second.is_set()
    assert harness.closed == [old]


def test_a_closed_pool_leases_nothing(harness: Harness) -> None:
    harness.pool.close()

    with pytest.raises(PoolClosedError), harness.pool.lease(Route("s1")):
        pass
    assert harness.built == []
    assert harness.resolved == []


def test_a_router_failing_to_close_does_not_keep_others_open(
    harness: Harness, caplog: pytest.LogCaptureFixture
) -> None:
    routers = [harness.take(Route("s1")), harness.take(Route("s2"))]

    def failing_close(router: Router) -> None:
        harness.closed.append(router)
        if router is routers[0]:
            raise RuntimeError("close failed")

    harness.pool._retire = failing_close

    harness.pool.close()

    assert harness.closed == routers
    assert "failed to close" in caplog.text


@pytest.mark.parametrize("read_again", ["lease", "refresh"])
def test_secrets_read_before_a_rotation_another_lease_saw_are_read_again(harness: Harness, read_again: str) -> None:
    harness.take(Route("s1"))
    read, rotated = harness.pool._resolve, []

    def rotate_during_the_read(set_id: str) -> Secret:
        old = read(set_id)
        if not rotated:
            rotated.append(set_id)
            harness.secrets["s1"] = "b"
            harness.take(Route("s1"))
        return old

    harness.pool._resolve = rotate_during_the_read
    if read_again == "lease":
        harness.take(Route("s1"))
    else:
        harness.pool.refresh("s1")

    first, current = harness.built
    assert harness.closed == [first]
    assert harness.take(Route("s1")) is current


def test_a_pool_closed_during_a_read_leases_nothing(harness: Harness) -> None:
    read = harness.pool._resolve

    def close_during_the_read(set_id: str) -> Secret:
        harness.pool.close()
        return read(set_id)

    harness.pool._resolve = close_during_the_read

    with pytest.raises(PoolClosedError):
        harness.take(Route("s1"))
    assert harness.built == []


async def test_an_async_lease_reads_off_the_loop_and_builds_on_it() -> None:
    threads: dict[str, int] = {}

    def resolve(_: str) -> Secret:
        threads["read"] = threading.get_ident()
        return Secret("a")

    def build(key: PoolKey, _: Secret) -> Router:
        threads["build"] = threading.get_ident()
        return Router(key, 0)

    pool: RouterPool[Router, Secret] = RouterPool(resolve, build, lambda _: None)
    async with pool.lease_async(Route("s1")):
        pass

    assert threads["read"] != threading.get_ident() == threads["build"]


async def test_an_async_lease_checks_its_route_before_reading_a_secret(harness: Harness) -> None:
    def refuse(_: Route) -> None:
        raise CredentialError("no such route")

    harness.pool._check = refuse

    with pytest.raises(CredentialError):
        async with harness.pool.lease_async(Route("s1")):
            pass
    assert harness.resolved == []


async def test_an_async_lease_reads_again_and_keeps_a_rotated_router_until_it_ends(harness: Harness) -> None:
    async with harness.pool.lease_async(Route("s1")) as old:
        harness.secrets["s1"] = "b"
        async with harness.pool.lease_async(Route("s1")) as new:
            assert new is not old
            assert harness.closed == []
    assert harness.closed == [old]
