"""The pool's lifecycle: drain events across rotations, a closed pool, and a router that fails to close."""

from __future__ import annotations

import pytest

from tests.gateway.providers.test_pool import Harness, Router, Secret
from web_router_gateway.providers import PoolClosedError, PoolKey, Route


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


def test_a_router_built_while_the_pool_closes_is_closed(harness: Harness) -> None:
    build = harness.build

    def closing_build(key: PoolKey, secret: Secret) -> Router:
        harness.pool.close()
        return build(key, secret)

    harness.pool._build = closing_build

    with pytest.raises(PoolClosedError), harness.pool.lease(Route("s1")):
        pass
    assert harness.closed == harness.built
    assert len(harness.pool) == 0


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
