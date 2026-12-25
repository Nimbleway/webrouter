"""Routing profiles: gateway.yaml holds only a profile it can build; a network decider then needs the switch."""

from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator, Iterator
from typing import Any, cast

import pytest
from pydantic import ValidationError

from web_router.routing.registry import register_router, unregister_router
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.config import GatewayConfig
from web_router_gateway.config.routers import router_arguments
from web_router_gateway.constants_providers import MSG_DECIDERS_OFF
from web_router_gateway.execution import ExecutionCode, ExecutionError, Executor, Grant, grant_for
from web_router_gateway.providers import Route
from web_router_gateway.providers.profiles import profile_refusal

URL = "https://router.example.com/route"
SECRET = "env:GW_ROUTER_KEY"
FREE = {"decision_cost_usd": 0}
TEAM = "research"
CALLER = Principal(Plane.DATA, "kidcaller001", TEAM, None, None, frozenset())
REMOTE = {"router": "remote", "options": {"url": URL}, "secret": SECRET}


@pytest.fixture(autouse=True)
def plugin() -> Iterator[None]:
    """An installed plugin router the Gateway does not know, so it is taken to ask over the network."""
    register_router("acme-plugin", lambda: lambda request: None)
    yield
    unregister_router("acme-plugin")


PASTED = "pasted-into-an-option"


def _config(profile: dict[str, Any], *, external: bool = False) -> GatewayConfig:
    routing = {"profiles": [{"id": "p", **profile}], "external_deciders": external}
    sets = {"credential_sets": [{"id": "s", "members": ["c"]}]}
    credentials = {"credentials": [{"id": "c", "vendor": "tavily", "values": {"api_key": "env:GW_TAVILY"}}]}
    return GatewayConfig.model_validate(
        {"routing": routing, "teams": [{"id": TEAM, "profile": "p"}], **sets, **credentials}
    )


def _fallback(*members: Any) -> dict[str, Any]:
    return {"router": "fallback", "options": {"routers": list(members)}}


LOCAL = [
    {"router": "preferred", "options": {"prefer": "cheap"}},
    {"router": "fallback", "options": {"routers": ["rules", {"name": "preferred", "prefer": "cheap"}]}},
]
NETWORK = [REMOTE, {"router": "acme-plugin"}, _fallback("rules", {"name": "remote", "url": URL}) | {"secret": SECRET}]


@pytest.mark.parametrize("profile", LOCAL)
def test_a_local_router_runs_with_the_switch_off(profile: dict[str, Any]) -> None:
    assert profile_refusal(_config(profile), "p") is None


@pytest.mark.parametrize("profile", NETWORK)
def test_a_network_decider_is_refused_while_the_switch_is_off(profile: dict[str, Any]) -> None:
    grant = grant_for(_config(profile), CALLER)

    assert profile_refusal(_config(profile), "p") == MSG_DECIDERS_OFF
    with pytest.raises(ExecutionError) as refused:
        grant.route(None)
    assert refused.value.code is ExecutionCode.ROUTING_UNAVAILABLE


@pytest.mark.parametrize("provider", [None, "auto", "AUTO", "search:auto"])
def test_only_a_call_that_names_its_backend_skips_a_refused_profile(provider: str | None) -> None:
    grant = grant_for(_config(REMOTE), CALLER)

    assert grant.route("tavily") == Route("s")
    with pytest.raises(ExecutionError):
        grant.route(provider)


@pytest.mark.parametrize(
    ("profile", "problem"),
    [
        ({"router": "auto"}, "auto is the order"),
        ({"id": "auto", "router": "preferred", "options": {"prefer": "cheap"}}, "auto is the order"),
        (REMOTE | {"router": "remote "}, "spaces around it"),
        (_fallback(" llm") | {"secret": SECRET}, "spaces around it"),
        (_fallback({"name": "fallback", "routers": []}), "itself a fallback"),
        (_fallback("remote", "llm") | {"secret": SECRET}, "two of its members"),
        ({"router": "remote", "options": {"url": URL}}, "secret reference"),
        ({"router": "preferred", "options": {"prefer": "cheap"}, "secret": SECRET}, "no remote, llm"),
        ({"router": "remot"}, "cannot be built.*remot"),
        ({"router": "preferred"}, "cannot be built"),
        ({"router": "preferred", "options": {"prefer": "chep"}}, "cannot be built"),
        (_fallback("preferred", {"router": "rules"}), "cannot be built"),
        ({"router": "fallback", "options": {"routers": ["cheapest_first"], "route_tools": [PASTED]}}, r"\[.\(hidden"),
        ({"router": "preferred", "options": {"prefer": "accurate", "accuracy": {"search": {"exa": 2}}}}, "at 2: a"),
    ],
)
def test_a_profile_that_cannot_run_stops_gateway_yaml_loading(profile: dict[str, Any], problem: str) -> None:
    with pytest.raises(ValidationError, match=problem):
        _config(profile)


@pytest.mark.parametrize("scores", [{"exa": PASTED}, {PASTED: 0.5}, {"exa": 123456789}, None])
def test_a_refused_profile_never_echoes_what_its_options_hold(scores: dict[str, Any] | None) -> None:
    options = {"prefer": PASTED} if scores is None else {"prefer": "accurate", "accuracy": {"search": scores}}
    with pytest.raises(ValidationError) as refused:  # the library's reason quotes the value: it may be a pasted key
        _config({"router": "preferred", "options": options})

    message = refused.value.errors()[0]["msg"]
    assert "cannot be built" in message and PASTED not in message and "123456789" not in message


@pytest.mark.parametrize("pasted", ["pasted\\into", "pasted'into", 'pasted"into', "pasted'in\"to"])
@pytest.mark.parametrize("where", ["prefer", "score"])
def test_a_refused_profile_hides_a_value_its_reason_quotes_escaped(pasted: str, where: str) -> None:
    scores = {"search": {"exa": pasted}}  # the reason quotes the value with repr(), which escapes some characters
    options = {"prefer": pasted} if where == "prefer" else {"prefer": "accurate", "accuracy": scores}
    with pytest.raises(ValidationError) as refused:
        _config({"router": "preferred", "options": options})

    assert "pasted" not in refused.value.errors()[0]["msg"]


def test_a_team_runs_on_its_granted_profile() -> None:
    grant = grant_for(_config(LOCAL[0]), CALLER)

    assert grant.route(None) == Route("s", profile="p")
    unprofiled = _config(LOCAL[0]).model_copy(update={"teams": ()})
    assert grant_for(unprofiled, CALLER).route(None) == Route("s")


@pytest.mark.parametrize(
    "options", [{"url": URL, "api_key": "x"}, {"api_key_env": "X"}, {"routers": [{"name": "remote", "api_key": "x"}]}]
)
def test_a_key_in_options_is_refused_when_gateway_yaml_loads(options: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="api_key or api_key_env"):
        _config({"router": "remote", "options": options, "secret": SECRET}, external=True)


@pytest.mark.parametrize(
    "profile",
    [
        REMOTE,
        {"router": "acme-plugin", "options": {"decision_cost_usd": 0.001}},
        {"router": "acme-plugin", "options": {"decision_cost_usd": "0"}},
        {"router": "acme-plugin", "options": {"decision_cost_usd": False}},
        {"router": "acme-plugin", "options": {"decision_cost_usd": float("nan")}},
        {"router": "acme-plugin", "options": {"decision_cost_usd": float("inf")}},
        _fallback("preferred", "acme-plugin"),
        {"router": "fallback", "options": {"routers": "acme-plugin", **FREE}},
    ],
)
def test_with_the_switch_on_a_network_decider_must_be_declared_free(profile: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="decision_cost_usd: 0"):
        _config(profile, external=True)
    with contextlib.suppress(ValidationError):  # off, the price is never read
        assert profile_refusal(_config(profile), "p") == MSG_DECIDERS_OFF


def test_with_the_switch_on_a_free_decider_loads_and_runs() -> None:
    config = _config(REMOTE | {"options": {"url": URL, **FREE}}, external=True)

    assert profile_refusal(config, "p") is None


def test_a_team_profile_gateway_yaml_does_not_define_is_refused() -> None:
    with pytest.raises(ValidationError, match=r"routing\.profiles"):
        GatewayConfig.model_validate({"teams": [{"id": TEAM, "profile": "missing"}]})


def test_only_the_keyed_decider_is_given_the_key_and_the_price_is_taken_out() -> None:
    options: dict[str, Any] = {"routers": ["preferred", "remote", {"name": "acme-plugin", **FREE}]}
    routers = router_arguments("fallback", options, "k")["router_config"]["routers"]
    mapped = router_arguments("fallback", {"routers": [{"name": "llm", "model": "m", **FREE}]}, "k")

    assert routers == ["preferred", {"name": "remote", "api_key": "k"}, {"name": "acme-plugin"}]
    assert mapped["router_config"]["routers"] == [{"name": "llm", "model": "m", "api_key": "k"}]
    assert options == {"routers": ["preferred", "remote", {"name": "acme-plugin", **FREE}]}  # gateway.yaml's stays
    single = router_arguments("remote", {"url": URL, **FREE}, "k")
    assert single == {"router": "remote", "router_config": {"url": URL, "api_key": "k"}}


class _SpyPool:
    """A pool that records the route each lease asks for."""

    def __init__(self) -> None:
        self.routes: list[Route] = []

    @contextlib.asynccontextmanager
    async def lease_async(self, route: Route) -> AsyncIterator[object]:
        self.routes.append(route)
        yield object()


async def test_a_call_leases_a_router_on_its_grants_profile_unless_it_names_a_backend() -> None:
    pool = _SpyPool()
    executor = Executor(_config(LOCAL[0]), cast(Any, pool), cast(Any, None), cast(Any, None))

    async with executor.lease(Grant("s", profile="p")):
        pass
    async with executor.lease(Grant("s", profile="p"), "tavily"):
        pass

    assert pool.routes == [Route("s", profile="p"), Route("s")]
