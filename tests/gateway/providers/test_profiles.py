"""Routing profiles: local routers always run; a network decider needs the switch, a key and a single keyed member."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest
from pydantic import ValidationError

from web_router_gateway.auth import Plane, Principal
from web_router_gateway.config import GatewayConfig
from web_router_gateway.constants_providers import (
    MSG_DECIDERS_OFF,
    MSG_PROFILE_NESTED,
    MSG_PROFILE_NO_SECRET,
    MSG_PROFILE_TWO_KEYED,
)
from web_router_gateway.execution import ExecutionCode, ExecutionError, Executor, Grant, grant_for
from web_router_gateway.providers import Route
from web_router_gateway.providers.profiles import profile_refusal, router_arguments

URL = "https://router.example.com/route"
SECRET = "env:GW_ROUTER_KEY"
TEAM = "research"
CALLER = Principal(Plane.DATA, "kidcaller001", TEAM, None, None, frozenset())


def _config(profile: dict[str, Any], *, external: bool = False) -> GatewayConfig:
    routing = {"profiles": [{"id": "p", **profile}], "external_deciders": external}
    sets = {"credential_sets": [{"id": "s", "members": ["c"]}]}
    credentials = {"credentials": [{"id": "c", "vendor": "tavily", "values": {"api_key": "env:GW_TAVILY"}}]}
    return GatewayConfig.model_validate(
        {"routing": routing, "teams": [{"id": TEAM, "profile": "p"}], **sets, **credentials}
    )


LOCAL = [
    {"router": "auto"},
    {"router": "rules", "options": {"rules": []}},
    {"router": "cheapest_first"},
    {"router": "preferred"},
    {"router": "data-driven"},
    {"router": "fallback", "options": {"routers": ["cheapest_first", {"name": "preferred"}]}},
]
NETWORK = [
    {"router": "remote", "options": {"url": URL}, "secret": SECRET},
    {"router": "llm", "options": {"base_url": "http://127.0.0.1:11434/v1", "model": "m"}, "secret": SECRET},
    {"router": "gemini", "secret": SECRET},
    {"router": "systemone", "secret": SECRET},
    {"router": "acme-plugin"},
    {"router": "fallback", "options": {"routers": ["cheapest_first", {"name": "remote", "url": URL}]}},
    {"router": "fallback", "options": {"routers": ["preferred", {"router": "rules"}]}},
    {"router": "fallback", "options": {"routers": "remote"}},
]


@pytest.mark.parametrize("profile", LOCAL)
@pytest.mark.parametrize("external", [False, True])
def test_a_local_router_runs_whatever_the_switch(profile: dict[str, Any], external: bool) -> None:
    assert profile_refusal(_config(profile, external=external), "p") is None


@pytest.mark.parametrize("profile", NETWORK)
def test_a_network_decider_is_refused_while_the_switch_is_off(profile: dict[str, Any]) -> None:
    config = _config(profile)

    assert profile_refusal(config, "p") == MSG_DECIDERS_OFF
    with pytest.raises(ExecutionError) as refused:
        grant_for(config, CALLER)
    assert refused.value.code is ExecutionCode.ROUTING_UNAVAILABLE


@pytest.mark.parametrize(
    ("profile", "refusal"),
    [
        ({"router": "remote", "options": {"url": URL}}, MSG_PROFILE_NO_SECRET),
        ({"router": "fallback", "options": {"routers": ["remote", "llm"]}, "secret": SECRET}, MSG_PROFILE_TWO_KEYED),
        ({"router": "fallback", "options": {"routers": [{"name": "fallback", "routers": []}]}}, MSG_PROFILE_NESTED),
        ({"router": "remote", "options": {"url": URL}, "secret": SECRET}, None),
    ],
)
def test_with_the_switch_on_a_decider_still_needs_one_key(profile: dict[str, Any], refusal: str | None) -> None:
    assert profile_refusal(_config(profile, external=True), "p") == refusal


def test_a_team_runs_on_its_granted_profile() -> None:
    grant = grant_for(_config({"router": "preferred"}), CALLER)

    assert grant.profile == "p"
    unprofiled = _config({"router": "preferred"}).model_copy(update={"teams": ()})
    assert grant_for(unprofiled, CALLER).profile == "auto"


@pytest.mark.parametrize(
    "options", [{"url": URL, "api_key": "x"}, {"api_key_env": "X"}, {"routers": [{"name": "remote", "api_key": "x"}]}]
)
def test_a_key_in_options_is_refused_when_gateway_yaml_loads(options: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="api_key or api_key_env"):
        _config({"router": "remote", "options": options, "secret": SECRET}, external=True)


def test_a_team_profile_gateway_yaml_does_not_define_is_refused() -> None:
    with pytest.raises(ValidationError, match=r"routing\.profiles"):
        GatewayConfig.model_validate({"teams": [{"id": TEAM, "profile": "missing"}]})


def _arguments(members: list[Any]) -> list[Any]:
    profile = _config({"router": "fallback", "options": {"routers": members}}, external=True).routing.profiles[0]
    routers: list[Any] = router_arguments(profile, "k")["router_config"]["routers"]
    return routers


def test_the_keyed_decider_is_given_the_profiles_key_and_no_other_member_is() -> None:
    assert _arguments(["preferred", "remote"]) == ["preferred", {"name": "remote", "api_key": "k"}]
    assert _arguments([{"name": "llm", "model": "m"}]) == [{"name": "llm", "model": "m", "api_key": "k"}]
    single = _config({"router": "remote", "options": {"url": URL}, "secret": SECRET}).routing.profiles[0]
    assert router_arguments(single, "k") == {"router": "remote", "router_config": {"url": URL, "api_key": "k"}}
    assert router_arguments(None, "k") == {}


class _SpyPool:
    """A pool that records the route each lease asks for."""

    def __init__(self) -> None:
        self.routes: list[Route] = []

    @contextlib.asynccontextmanager
    async def lease_async(self, route: Route) -> AsyncIterator[object]:
        self.routes.append(route)
        yield object()


async def test_a_call_leases_a_router_on_its_grants_profile() -> None:
    pool = _SpyPool()
    executor = Executor(_config({"router": "preferred"}), cast(Any, pool), cast(Any, None), cast(Any, None))

    async with executor.lease(Grant("s", profile="p")):
        pass

    assert pool.routes == [Route("s", profile="p")]
