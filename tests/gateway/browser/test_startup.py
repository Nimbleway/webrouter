"""``up`` offers browser sessions only when gateway.yaml says so, and refuses vendors and rules it cannot honour."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from tests.gateway.browser.conftest import MINUTE_MICROS, Stand
from tests.gateway.execution.conftest import SET, TEAM
from tests.gateway.mcp.conftest import listed
from tests.gateway.storage.conftest import sqlite_target

from web_router.constants import MCP_BROWSER_TOOLS
from web_router_gateway.auth import KeyCache, create_virtual_key
from web_router_gateway.config import GatewayConfig
from web_router_gateway.providers import LoopCloser
from web_router_gateway.requests import RequestDigester
from web_router_gateway.server.data import DataPlane, open_data_plane


def plane(tmp_path: Path, enabled: bool) -> DataPlane:
    config = sqlite_target(tmp_path).config.model_copy(
        update={"browser": GatewayConfig.model_validate({"browser": {"enabled": enabled}}).browser}
    )
    return open_data_plane(config, create_engine("sqlite://"), RequestDigester((b"test-browser",)))


async def test_sessions_are_off_unless_enabled(tmp_path: Path) -> None:
    off, on = plane(tmp_path, False), plane(tmp_path, True)
    assert off.browsers is None and on.browsers is not None
    await off.aclose()
    await on.aclose()


async def test_closing_the_data_plane_ends_and_settles_an_open_session(stand: Stand) -> None:
    table, open_session = stand.browsers()
    await open_session()
    await DataPlane(table._config, stand.rig.pool, LoopCloser(), stand.rig.claims(), table).aclose()
    assert not stand.steel.running
    assert stand.holds() == [("settled", MINUTE_MICROS)]


async def test_the_app_up_serves_offers_the_sessions_it_opened(stand: Stand) -> None:
    table, _ = stand.browsers(
        policy={"default": {"methods": ["browser"]}},
        credentials=[{"id": "steel", "vendor": "steel", "values": {"api_key": "env:GW_TEST_STEEL_KEY"}}],
        credential_sets=[{"id": SET, "members": ["steel"]}],
    )
    engine = stand.rig.engine
    app = DataPlane(table._config, stand.rig.pool, LoopCloser(), stand.rig.claims(), table).app(KeyCache(engine))
    headers = {"Authorization": f"Bearer {create_virtual_key(engine, team=TEAM).token}"}
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://gateway", headers=headers) as client:
        assert await listed(client) == [*MCP_BROWSER_TOOLS, "browser_status", "fetch_raw"]


@pytest.mark.parametrize("rule", ["deny", "allow"])
def test_a_domain_rule_no_session_would_follow_is_refused(rule: str) -> None:
    policy = {"default": {"domains": {rule: ["example.com"]}}}
    GatewayConfig.model_validate({"policy": policy})
    with pytest.raises(ValidationError, match=r"does not enforce policy\.default\.domains"):
        GatewayConfig.model_validate({"policy": policy, "browser": {"enabled": True}})


def test_a_browser_on_the_gateways_own_machine_cannot_be_named() -> None:
    with pytest.raises(ValidationError):
        GatewayConfig.model_validate({"browser": {"vendors": ["steel", "local"]}})


@pytest.mark.parametrize("named", ["wrk_abcdefghijkl", "abcdefghijk", "ABCDEFGHIJKL"])
def test_a_takeover_key_is_named_by_its_id(named: str) -> None:
    GatewayConfig.model_validate({"browser": {"takeover_keys": ["abcdefghijkl"]}})
    with pytest.raises(ValidationError, match="takeover_keys"):
        GatewayConfig.model_validate({"browser": {"takeover_keys": [named]}})
