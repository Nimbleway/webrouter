"""A pool over a ``stored: true`` credential: refused at once without its key, then read again on every lease."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.providers.conftest import gateway_config
from tests.gateway.secrets.helpers import KEY_VARIABLE, new_key
from web_router_gateway.config import GatewayConfig
from web_router_gateway.providers import CredentialError, LoopCloser, Route, gateway_pool
from web_router_gateway.secrets import SecretsError, bootstrap
from web_router_gateway.storage import open_store

KEY = {KEY_VARIABLE: new_key()}


@pytest.fixture
def config(tmp_path: Path) -> GatewayConfig:
    return gateway_config(
        tmp_path,
        data_dir=str(tmp_path / "data"),
        secrets={"master_key": f"env:{KEY_VARIABLE}"},
        credentials=[{"id": "tavily-db", "vendor": "tavily", "stored": True}],
        credential_sets=[{"id": "main", "members": ["tavily-db"]}],
    )


@pytest.fixture
def engine(config: GatewayConfig) -> Iterator[Engine]:
    with open_store(config, migrate_schema=True) as store:
        yield store.engine


async def test_a_replaced_key_reaches_the_next_lease(config: GatewayConfig, engine: Engine) -> None:
    vault, closer = bootstrap(engine, config, KEY), LoopCloser()
    pool = gateway_pool(config, KEY, closer, engine)
    with pytest.raises(CredentialError, match="no secret is stored"), pool.lease(Route("main")):
        pass

    vendor = FakeVendor({"test-tavily-1": "tavily@1", "test-tavily-2": "tavily@2"})
    with vendor.installed("tavily", methods=["search"]):
        for key in ("test-tavily-1", "test-tavily-2"):
            vault.write("tavily-db", {"api_key": key})
            with pool.lease(Route("main")) as router:
                await router.search("q", provider="tavily")
    pool.close()
    await closer.wait()

    assert [call.alias for call in vendor.ledger.calls] == ["tavily@1", "tavily@2"]


def test_a_stored_value_that_is_not_utf8_is_refused_until_it_is_replaced(config: GatewayConfig, engine: Engine) -> None:
    vault = bootstrap(engine, config, KEY)
    vault.write("tavily-db", {"api_key": "test-tavily-1", "other": "Zq9\ud800Xw7"})  # one bad value is enough
    pool = gateway_pool(config, KEY, engine=engine)

    with pytest.raises(CredentialError, match="not UTF-8") as raised, pool.lease(Route("main")):
        pass
    assert raised.value.__context__ is None

    vault.write("tavily-db", {"api_key": "test-tavily-1"})
    with pool.lease(Route("main")):
        pass
    pool.close()


def test_a_wrong_key_stops_the_pool_from_being_built(config: GatewayConfig, engine: Engine) -> None:
    bootstrap(engine, config, KEY)

    with pytest.raises(SecretsError, match="not the one"):
        gateway_pool(config, {KEY_VARIABLE: new_key()}, engine=engine)


def test_a_pool_is_not_built_while_the_database_holds_no_credential(config: GatewayConfig, engine: Engine) -> None:
    for given, expected in ((engine, "the database holds none"), (None, "given no database")):
        with pytest.raises(SecretsError, match=expected):
            gateway_pool(config, KEY, engine=given)
