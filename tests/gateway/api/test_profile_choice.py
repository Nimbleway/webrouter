"""A call names its routing profile: one its team allows runs on it; any other is refused before anything is held."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.api.conftest import HOLDS_A, SET, TEAM, Holding, Rig, config
from tests.gateway.api.test_refusals import refusal
from tests.gateway.isolation.accounts import CHAIN
from tests.gateway.mcp.conftest import call, refused, rpc
from tests.gateway.mcp.test_options import tools
from web_router_gateway.config import GatewayConfig
from web_router_gateway.execution import Call, Grant, grant_for
from web_router_gateway.providers import Route
from web_router_gateway.storage.models import budget_reservations

PROFILES = [
    {"id": "cheap", "router": "preferred", "options": {"prefer": "cheap"}},
    {"id": "ranked", "router": "remote", "options": {"url": "https://router.example.com/route"}, "secret": "env:K"},
    {"id": "other", "router": "rules"},
]
GATEWAY = config(
    **HOLDS_A, routing={"profiles": PROFILES}, teams=[{"id": TEAM, "allowed_profiles": ["cheap", "ranked"]}]
)


class Recording:
    """The pool, recording the route of each lease."""

    def __init__(self, pool: Any) -> None:
        self.pool, self.routes = pool, list[Route]()

    def lease_async(self, route: Route) -> Any:
        self.routes.append(route)
        return self.pool.lease_async(route)

    def __getattr__(self, name: str) -> Any:
        return getattr(self.pool, name)


@pytest.fixture
def pool(rig: Rig) -> Recording:
    return Recording(rig.pool)


@contextlib.asynccontextmanager
async def client(rig: Rig, pool: Recording) -> AsyncIterator[Any]:
    app = rig.app(GATEWAY, pool=pool, grants=lambda principal: grant_for(GATEWAY, principal))
    async with rig.client(app) as built:
        yield built


def held(rig: Rig) -> int:
    with rig.engine.connect() as connection:
        return int(connection.execute(select(func.count()).select_from(budget_reservations)).scalar_one())


async def test_a_call_runs_on_a_profile_its_team_allows(rig: Rig, pool: Recording, vendor: FakeVendor) -> None:
    async with client(rig, pool) as gateway:
        named = await gateway.post("/v1/search", json={"query": "q", "routing_profile": "cheap"})
        unnamed = await gateway.post("/v1/search", json={"query": "q"})
        own = await gateway.post("/v1/search", json={"query": "q", "routing_profile": "auto"})
    assert [named.status_code, unnamed.status_code, own.status_code] == [200] * 3, named.text
    assert pool.routes[-3:] == [Route(SET, profile="cheap"), Route(SET), Route(SET)]


@pytest.mark.parametrize(
    ("body", "status", "code"),
    [
        ({"routing_profile": "other"}, 403, "profile_not_allowed"),  # defined, but not this team's
        ({"routing_profile": "missing"}, 403, "profile_not_allowed"),  # answered alike: no profile list leaks
        ({"routing_profile": "ranked"}, 503, "routing_unavailable"),  # allowed, but its decider needs the switch
        ({"routing_profile": "cheap", "provider": CHAIN[0]}, 400, "invalid_request"),  # a named vendor is not routed
        ({"routing_profile": ""}, 400, "invalid_request"),
    ],
)
async def test_a_profile_the_call_may_not_run_on_sends_and_holds_nothing(
    rig: Rig, pool: Recording, vendor: FakeVendor, body: dict[str, str], status: int, code: str
) -> None:
    async with client(rig, pool) as gateway:
        refusal(await gateway.post("/v1/search", json={"query": "q", **body}), status, code)
    assert not vendor.ledger.calls and held(rig) == 0


async def test_mcp_offers_the_profiles_that_can_run_and_runs_on_the_one_named(
    rig: Rig, pool: Recording, vendor: FakeVendor
) -> None:
    async with client(rig, pool) as gateway:
        tools = {tool["name"]: tool for tool in (await rpc(gateway, "tools/list"))["tools"]}
        ran = await call(gateway, "search", {"query": "q", "routing_profile": "cheap"})
        denied = await call(gateway, "search", {"query": "q", "routing_profile": "other"})
    assert tools["search"]["inputSchema"]["properties"]["routing_profile"]["enum"] == ["auto", "cheap"]
    assert ran["isError"] is False and Route(SET, profile="cheap") in pool.routes
    refused(denied, "profile_not_allowed")


def test_allowed_profiles_must_be_defined_and_listed_once() -> None:
    routing = {"profiles": PROFILES[:1]}
    for allowed, match in ((["missing"], r"routing\.profiles"), (["cheap", "cheap"], "allowed_profiles")):
        with pytest.raises(ValidationError, match=match):
            GatewayConfig.model_validate({"routing": routing, "teams": [{"id": TEAM, "allowed_profiles": allowed}]})


def test_a_named_profile_is_part_of_what_a_retry_must_repeat() -> None:
    plain = Call("search", {"query": "q"}, "auto")
    assert "profile" not in plain.inputs()  # a retry key claimed before profiles could be named still matches
    assert Call("search", {"query": "q"}, "auto", profile="cheap").inputs() != plain.inputs()


async def test_mcp_offers_a_choice_only_among_profiles_that_can_run_even_with_no_router_to_ask(rig: Rig) -> None:
    own_off = Grant(SET, profile="ranked", allowed=frozenset({"cheap", "other"}), unrunnable=frozenset({"ranked"}))
    search = (await tools(rig, rig.app(grants=lambda _: own_off)))["search"]
    assert search["inputSchema"]["properties"]["routing_profile"]["enum"] == ["cheap", "other"]
    one_runs = Grant(SET, allowed=frozenset({"ranked"}), unrunnable=frozenset({"ranked"}))
    assert (
        "routing_profile"
        not in (await tools(rig, rig.app(grants=lambda _: one_runs)))["search"]["inputSchema"]["properties"]
    )


async def test_mcp_still_says_a_tool_with_no_vendor_is_not_available_to_a_key_that_can_choose(
    rig: Rig, holding: Holding
) -> None:
    answer = (await tools(rig, holding("nimble", allowed=frozenset({"cheap"}))))["answer"]
    assert "Not available now" in answer["description"]
