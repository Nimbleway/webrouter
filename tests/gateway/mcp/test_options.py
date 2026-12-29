"""The tools offer only what a call by the key could run with now, read from the library's capability and price data."""

from __future__ import annotations

import itertools
import json
import re
from typing import Any

import pytest

from tests.gateway.api.conftest import SET, Holding, Rig
from tests.gateway.mcp.conftest import call, refused, rpc
from web_router.exceptions import UnsupportedParameterError
from web_router.registry_answer import every_provider_name
from web_router.routing import PriceSnapshot
from web_router.types import SearchRequest
from web_router_gateway.api.bodies import body_model
from web_router_gateway.constants_providers import PROFILE_AUTO
from web_router_gateway.execution import Call, Grant
from web_router_gateway.execution.constants import HINTS
from web_router_gateway.execution.fit import Fit
from web_router_gateway.execution.hold import Hold
from web_router_gateway.mcp.options import NEVER_OFFERED, SAMPLES, tool_of
from web_router_gateway.mcp.tools import SHAPERS
from web_router_gateway.providers import Route
from web_router_gateway.providers.errors import CredentialError

GENERIC = {"auto", "max", "local", "you"}
"""Backend names that are also plain words the schemas use."""


async def tools(rig: Rig, app: Any) -> dict[str, dict[str, Any]]:
    async with rig.client(app) as client:
        return {tool["name"]: tool for tool in (await rpc(client, "tools/list"))["tools"]}


def options(tool: dict[str, Any]) -> dict[str, list[Any]]:
    """Each option ``tool`` offers with the values it lists, or a sample value when it lists none."""
    properties, needed = tool["inputSchema"]["properties"], tool["inputSchema"]["required"]
    return {
        name: next((one["enum"] for one in field["anyOf"] if "enum" in one), None) or [SAMPLES[name]]
        for name, field in properties.items()
        if name not in needed
    }


async def test_a_nimble_only_key_is_offered_what_nimble_takes(rig: Rig, holding: Holding) -> None:
    offered = await tools(rig, holding("nimble"))
    search = options(offered["search"])
    assert {"recency", "country", "include_domains", "search_depth", "index"} <= set(search) and "effort" not in search
    assert "people" not in search["index"] and "news" in search["index"], "nimble searches no people index"
    assert options(offered["extract"]) == {"format": ["markdown", "html"]}


@pytest.mark.parametrize(
    ("vendors", "how", "effort"),
    [
        (("nimble", "exa"), {}, ["low", "medium", "high", "max"]),
        (("nimble", "parallel"), {}, ["low", "high", "max"]),
        (("nimble", "parallel"), {"policy": "flat:0.001"}, ["low", "medium", "high", "max"]),
        (("nimble", "exa"), {"providers": frozenset({"nimble"})}, None),
        (("nimble", "exa"), {"max_cost_micros": 6000}, None),
        (("nimble", "exa"), {"max_cost_micros": 15_000}, ["low"]),
    ],
    ids=[
        "a key that does",
        "one level unpriced",
        "unpriced allowed",
        "not granted",
        "over the key's cap",
        "one level under the cap",
    ],
)
async def test_keys_prices_grants_and_caps_each_change_what_is_offered(
    rig: Rig, holding: Holding, vendors: tuple[str, ...], how: dict[str, Any], effort: list[str] | None
) -> None:
    offered = await tools(rig, holding(*vendors, **how))
    assert options(offered["search"]).get("effort") == effort


async def test_each_offered_option_runs_alone(rig: Rig, holding: Holding, nimble_asked: list[SearchRequest]) -> None:
    app = holding("nimble")
    offered = options((await tools(rig, app))["search"])
    async with rig.client(app) as client:
        for name, value in [(name, value) for name, values in offered.items() for value in values]:
            result = await call(client, "search", {"query": "q", name: value})
            assert result["isError"] is False and "note" not in result["structuredContent"], (name, value, result)
            assert getattr(nimble_asked[-1], name) == value


async def test_each_pair_of_offered_options_runs_or_is_refused_by_name(rig: Rig, holding: Holding) -> None:
    """A hint gives way to whatever it is paired with; two filters no vendor takes together are both named."""
    offered = options((await tools(rig, holding("nimble")))["search"])
    cases = [
        ({"query": "q", one: first, two: second}, frozenset({one, two}))
        for (one, firsts), (two, seconds) in itertools.combinations(offered.items(), 2)
        for first, second in itertools.product(firsts, seconds)
    ]
    refusals = set()
    async with holding.pools[0].lease_async(Route(SET)) as router:
        for body, pair in cases:
            fit = Fit(router, Call("search", body, "auto", hints=HINTS), Grant(SET), "deny")
            try:
                hold, dropped = fit.fitted()
            except UnsupportedParameterError as error:
                assert set(error.parameters) == pair, (body, error)
                refusals.add(pair)
                continue
            assert isinstance(hold, Hold) and set(dropped) <= HINTS & pair, body
    assert not any(pair & HINTS for pair in refusals), refusals


async def test_answer_with_no_vendor_stays_listed_and_says_who_can_add_one(rig: Rig, holding: Holding) -> None:
    app = holding("nimble")
    answer = (await tools(rig, app))["answer"]
    assert "Not available now" in answer["description"] and "admin to add a key" in answer["description"]
    assert set(answer["inputSchema"]["properties"]) == {"query"}
    async with rig.client(app) as client:
        message = refused(await call(client, "answer", {"query": "q"}), "no_backend_configured")["message"]
    assert all(part in message for part in ("admin to add a key", "allow this key", "serves answer"))


async def test_a_tool_whose_every_vendor_is_unpriced_says_so(rig: Rig) -> None:
    offered = await tools(rig, rig.app(prices=PriceSnapshot))
    assert "no known price" in offered["search"]["description"]


async def test_a_tool_only_a_cheaper_option_fits_under_the_cap_is_not_called_unavailable(
    rig: Rig, holding: Holding
) -> None:
    app = holding("nimble", max_cost_micros=2000)  # below a normal search, above a lite one
    search = (await tools(rig, app))["search"]
    assert options(search)["search_depth"] == ["lite"] and "Not available now" not in search["description"]
    async with rig.client(app) as client:
        refused(await call(client, "search", {"query": "q"}), "cost_cap_exceeded")


async def test_with_no_router_to_ask_every_option_is_listed_and_logged(
    rig: Rig, holding: Holding, caplog: pytest.LogCaptureFixture
) -> None:
    app = holding("nimble")
    holding.pools[0].close()
    assert "effort" in options((await tools(rig, app))["search"])
    assert "every option is listed" in caplog.text


@pytest.mark.parametrize("why", ["switch off", "secret unreadable"])
async def test_a_profile_that_cannot_run_leaves_the_tools_as_listed_without_one(
    rig: Rig, holding: Holding, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    plain = await tools(rig, holding("nimble"))
    app = holding("nimble", profile="ranked", routing_refused=why == "switch off")
    pool, lease = holding.pools[-1], holding.pools[-1].lease_async

    def leased(route: Route) -> Any:
        if route.profile != PROFILE_AUTO:
            raise CredentialError("the profile's secret could not be read")
        return lease(route)

    monkeypatch.setattr(pool, "lease_async", leased)
    assert await tools(rig, app) == plain and "every option is listed" not in caplog.text
    async with rig.client(app) as client:  # a routed call still needs the profile
        refused(
            await call(client, "search", {"query": "q"}),
            "routing_unavailable" if why == "switch off" else "credentials_unavailable",
        )


@pytest.mark.parametrize("method", SHAPERS)
def test_no_tool_offers_a_vendor_choice_or_names_a_vendor(method: str) -> None:
    tool = tool_of(method)
    assert "provider" not in json.dumps(tool.input_schema), "no description speaks of naming one either"
    offered = set(tool.input_schema["properties"])
    assert not {"provider", "vendor", "mode", "provider_options", "vendor_options", "optimize_for"} & offered
    assert not {"profile", "include_raw"} & offered
    words = set(re.findall(r"[a-z0-9]+", json.dumps(tool.model_dump(mode="json")).lower()))
    assert not words & (set(every_provider_name()) - GENERIC)


@pytest.mark.parametrize("method", SHAPERS)
def test_every_option_has_a_way_to_be_tried(method: str) -> None:
    """A field added to a body model needs listed values or a sample, or the tools could not be listed."""
    fields = body_model(method).model_json_schema()["properties"]
    for name in set(fields) - NEVER_OFFERED:
        assert name in SAMPLES or any("enum" in one for one in fields[name]["anyOf"]), name
