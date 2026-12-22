"""The Gateway's pool end to end: async routers on the set's own keys, rotated with a call in flight."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.providers.conftest import gateway_config
from web_router import AsyncWebRouter
from web_router_gateway.config import GatewayConfig
from web_router_gateway.providers import CredentialError, LoopCloser, ResolvedSet, Route, RouterPool, gateway_pool
from web_router_gateway.secrets import bootstrap
from web_router_gateway.storage import open_store

KEYED = {"test-tavily-1": "tavily@1", "test-tavily-2": "tavily@2", "test-exa-1": "exa@main"}


class SpyCloser(LoopCloser):
    """Closes routers as the Gateway does, and remembers which."""

    def __init__(self) -> None:
        super().__init__()
        self.closed: list[AsyncWebRouter] = []

    def __call__(self, router: AsyncWebRouter) -> None:
        self.closed.append(router)
        super().__call__(router)


def _closed_on(router: AsyncWebRouter) -> list[asyncio.AbstractEventLoop]:
    """The loops ``router`` is closed on, from now on."""
    loops: list[asyncio.AbstractEventLoop] = []

    async def aclose() -> None:
        loops.append(asyncio.get_running_loop())

    router.aclose = aclose  # type: ignore[method-assign]
    return loops


@pytest.fixture
def fake() -> Iterator[FakeVendor]:
    vendor = FakeVendor(KEYED)
    with vendor.installed("tavily", "exa", methods=["search"]):
        yield vendor


async def test_a_rotation_keeps_the_running_call_on_its_keys(
    config: GatewayConfig, environ: dict[str, str], fake: FakeVendor, offline: list[object]
) -> None:
    closer = SpyCloser()
    pool = gateway_pool(config, environ, closer)

    with pool.lease(Route("main")) as before:
        environ["GW_TAVILY"] = "test-tavily-2"
        with pool.lease(Route("main")) as after:
            assert after is not before
            await after.search("q", provider="tavily")
        await before.search("q", provider="tavily")
        assert closer.closed == []
    await closer.wait()

    assert closer.closed == [before]
    assert [call.alias for call in fake.ledger.calls] == ["tavily@2", "tavily@1"]
    pool.close()
    await closer.wait()
    assert closer.closed == [before, after]
    assert offline == []


async def test_a_stored_credential_is_read_from_the_vault_on_every_lease(tmp_path: Path, fake: FakeVendor) -> None:
    config = gateway_config(
        tmp_path,
        data_dir=str(tmp_path / "data"),
        credentials=[{"id": "tavily-db", "vendor": "tavily", "stored": True}],
        credential_sets=[{"id": "main", "members": ["tavily-db"]}],
    )
    with open_store(config, migrate_schema=True) as store:
        vault, closer = bootstrap(store.engine, config), LoopCloser()
        pool = gateway_pool(config, {}, closer, vault)
        for refused in (pool, gateway_pool(config, {}, closer)):  # nothing stored yet, then no vault at all
            with pytest.raises(CredentialError, match="cannot be read"), refused.lease(Route("main")):
                pass
        for key in ("test-tavily-1", "test-tavily-2"):
            vault.write("tavily-db", {"api_key": key})
            with pool.lease(Route("main")) as router:
                await router.search("q", provider="tavily")
        pool.close()
        await closer.wait()

    assert [call.alias for call in fake.ledger.calls] == ["tavily@1", "tavily@2"]


async def test_a_missing_secret_fails_the_lease_closed(config: GatewayConfig, environ: dict[str, str]) -> None:
    del environ["GW_EXA"]
    pool = gateway_pool(config, environ, SpyCloser())

    with pytest.raises(CredentialError, match="cannot be read"), pool.lease(Route("main")):
        pass
    assert len(pool) == 0


@pytest.mark.parametrize("route", [Route("main", lane="nope"), Route("main", profile="ranked")])
def test_the_pool_refuses_a_route_gateway_yaml_cannot_serve(
    config: GatewayConfig, environ: dict[str, str], route: Route
) -> None:
    with pytest.raises(CredentialError), gateway_pool(config, environ, SpyCloser()).lease(route):
        pass


async def test_a_router_retired_off_its_loop_is_closed_on_it(config: GatewayConfig, environ: dict[str, str]) -> None:
    closer = SpyCloser()
    pool = gateway_pool(config, environ, closer)
    with pool.lease(Route("main")) as router:
        loops = _closed_on(router)

    await asyncio.to_thread(pool.close)
    await closer.wait()

    assert loops == [asyncio.get_running_loop()]


async def test_wait_covers_a_close_another_thread_just_queued(config: GatewayConfig, environ: dict[str, str]) -> None:
    closer = SpyCloser()
    pool = gateway_pool(config, environ, closer)
    with pool.lease(Route("main")) as router:
        loops = _closed_on(router)
    retiring = threading.Thread(target=pool.close)
    retiring.start()
    retiring.join()  # the close is queued for this loop, and nothing has yielded to it yet

    await closer.wait()

    assert loops == [asyncio.get_running_loop()]


def test_a_router_never_leased_on_a_loop_is_closed_without_one(config: GatewayConfig, environ: dict[str, str]) -> None:
    pool = gateway_pool(config, environ, SpyCloser())
    with pool.lease(Route("main")) as router:
        loops = _closed_on(router)

    pool.close()

    assert len(loops) == 1


async def test_a_router_retired_on_another_loop_is_closed_on_its_own(
    config: GatewayConfig, environ: dict[str, str]
) -> None:
    closer = SpyCloser()
    pool = gateway_pool(config, environ, closer)
    with pool.lease(Route("main")) as router:
        loops = _closed_on(router)

    await asyncio.to_thread(asyncio.run, _close_async(pool))
    await closer.wait()

    assert loops == [asyncio.get_running_loop()]


async def _close_async(pool: RouterPool[AsyncWebRouter, ResolvedSet]) -> None:
    pool.close()


async def test_a_failed_close_is_logged(
    config: GatewayConfig, environ: dict[str, str], caplog: pytest.LogCaptureFixture
) -> None:
    closer = SpyCloser()
    pool = gateway_pool(config, environ, closer)
    with pool.lease(Route("main")) as router:

        async def aclose() -> None:
            raise RuntimeError("close failed")

        router.aclose = aclose  # type: ignore[method-assign]

    pool.close()
    await closer.wait()

    assert "failed to close" in caplog.text


async def test_a_closer_that_saw_no_build_closes_on_the_running_loop(
    config: GatewayConfig, environ: dict[str, str]
) -> None:
    pool = gateway_pool(config, environ, SpyCloser())
    with pool.lease(Route("main")) as router:
        loops = _closed_on(router)
    closer = LoopCloser()

    closer(router)
    await closer.wait()

    assert loops == [asyncio.get_running_loop()]


def test_a_router_whose_loop_ended_closes_on_the_running_one(config: GatewayConfig, environ: dict[str, str]) -> None:
    pool = gateway_pool(config, environ, SpyCloser())

    async def lease() -> AsyncWebRouter:
        with pool.lease(Route("main")) as router:
            return router

    router = asyncio.run(lease())
    loops = _closed_on(router)

    async def close() -> asyncio.AbstractEventLoop:
        pool.close()
        await asyncio.sleep(0)
        return asyncio.get_running_loop()

    assert loops == [asyncio.run(close())]
