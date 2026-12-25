"""Generated master keys, and storage targets configured with them."""

from __future__ import annotations

import base64
import os
from dataclasses import replace
from typing import Any

from tests.gateway.storage.conftest import Target
from web_router_gateway.config import GatewayConfig
from web_router_gateway.secrets.vault import Vault
from web_router_gateway.storage import open_store
from web_router_gateway.storage.store import Store

KEY_VARIABLE = "GW_TEST_MASTER_KEY"
SECRET = "test-vendor-secret"


def new_key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def with_key(target: Target, key: str) -> Target:
    """``target`` with its master key in a variable, as a deployment that keeps the key elsewhere sets it."""
    config = configured(target, secrets={"master_key": f"env:{KEY_VARIABLE}"})
    return replace(target, config=config, environ={**target.environ, KEY_VARIABLE: key})


def configured(target: Target, **sections: Any) -> GatewayConfig:
    return GatewayConfig.model_validate({**target.config.model_dump(exclude_unset=True), **sections})


def open_target(target: Target) -> Store:
    return open_store(target.config, migrate_schema=True, environ=target.environ)


def store_credential(vault: Vault, credential_id: str, values: dict[str, str]) -> None:
    with vault.engine.begin() as connection:
        vault.write(connection, credential_id, values)
