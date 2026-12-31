"""A routing profile whose router is asked on no call the Gateway routes stops gateway.yaml loading, and says why."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.gateway.providers.test_profiles import FREE, PASTED, SECRET, URL, _fallback
from web_router.routing.decider_llm import llm_router
from web_router.routing.registry import register_router, unregister_router
from web_router_gateway.config import load_config
from web_router_gateway.constants import ROUTED_METHODS
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.execution.constants import LIVE_DATA, OPERATIONS

CHEAP = {"name": "preferred", "prefer": "cheap"}


def _model(name: str, **options: Any) -> dict[str, Any]:
    return {"router": name, "options": {"base_url": URL, "model": "m", **FREE, **options}, "secret": SECRET}


def _remote(*tools: str) -> dict[str, Any]:
    return {"router": "remote", "options": {"url": URL, "route_tools": list(tools), **FREE}, "secret": SECRET}


def _with_tools(profile: dict[str, Any], *tools: str) -> dict[str, Any]:
    return profile | {"options": profile["options"] | {"route_tools": list(tools)}}


UNASKED = {
    "rules": {"router": "rules"},
    "data-driven": {"router": "data-driven", "options": {"optimize_for": "cost"}},
    "llm by default": _model("llm"),
    "remote on research": _remote("research"),
    "fallback of unasked": _fallback("rules", "data-driven"),
    "fallback that says search": _with_tools(_fallback("rules"), "search"),
    "fallback that says research": _with_tools(_fallback(CHEAP), "research"),
}
ASKED = {
    "optimize_for": {"router": "optimize_for", "options": {"optimize_for": "cost"}},
    "cheapest_first": {"router": "cheapest_first"},
    "llm on search": _model("llm", route_tools=["search"]),
    "gemini by default": {"router": "gemini", "options": {**FREE}, "secret": SECRET},
    "systemone by default": _model("systemone"),
    "remote on extract": _remote("extract"),
    "fallback with one asked": _fallback("rules", CHEAP),
    "fallback on search": _with_tools(_fallback("rules", CHEAP), "search"),
}


def _load(tmp_path: Path, profile: dict[str, Any]) -> None:
    path = tmp_path / "gateway.yaml"
    routing = {"external_routers": True, "profiles": [{"id": "cheap-team", **profile}]}
    path.write_text(yaml.safe_dump({"routing": routing}), encoding="utf-8")
    load_config(path, environ={})


@pytest.mark.parametrize("profile", UNASKED.values(), ids=UNASKED)
def test_a_profile_whose_router_is_never_asked_is_refused_with_why(tmp_path: Path, profile: dict[str, Any]) -> None:
    with pytest.raises(GatewayConfigError) as refused:
        _load(tmp_path, profile)

    assert str(refused.value).splitlines()[1:] == [
        "- routing: routing profile cheap-team: its router is not asked about search, extract or answer calls, so it "
        "would order none of a team's calls; use one that is, such as optimize_for"
    ]


@pytest.mark.parametrize("profile", ASKED.values(), ids=ASKED)
def test_a_profile_asked_on_one_served_method_loads(tmp_path: Path, profile: dict[str, Any]) -> None:
    _load(tmp_path, profile)


class _Own:
    """An application's own router, which counts how often it is closed."""

    closed = 0

    def __init__(self, *, route_tools: Any) -> None:
        self.route_tools = route_tools

    def route(self, request: object) -> None:
        """Decides nothing."""

    def close(self) -> None:
        type(self).closed += 1


@pytest.fixture(params=["rules", "fallback"])
def own(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """A profile on an application's own router, registered under a library router's name."""
    monkeypatch.setattr(_Own, "closed", 0)
    register_router(request.param, _Own)
    yield {"router": request.param, "options": {"route_tools": ["search"], **FREE}}
    unregister_router(request.param)


def test_an_applications_own_router_is_judged_by_what_it_declares_and_closed(
    tmp_path: Path, own: dict[str, Any]
) -> None:
    _load(tmp_path, own)
    assert _Own.closed == 1

    with pytest.raises(GatewayConfigError, match="cannot be built"):  # refused once built, and closed all the same
        _load(tmp_path, _with_tools(own, "searches"))
    assert _Own.closed == 2


def test_an_applications_router_reads_no_environment_when_the_file_loads(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OWN_KEY", "k")  # a call's router could not read it either, so loading must not hide that
    register_router("own", lambda: llm_router(base_url=URL, model="m", api_key_env="OWN_KEY", route_tools=["search"]))
    try:
        with pytest.raises(GatewayConfigError, match="cannot be built"):
            _load(tmp_path, {"router": "own", "options": {**FREE}})
    finally:
        unregister_router("own")


def test_a_member_that_cannot_be_built_is_still_reported_first(tmp_path: Path) -> None:
    broken = _with_tools(_fallback("rules", {"name": "preferred", "prefer": PASTED}), "search")
    with pytest.raises(GatewayConfigError, match="cannot be built") as refused:
        _load(tmp_path, broken)

    assert PASTED not in str(refused.value)


def test_every_method_the_gateway_routes_is_checked() -> None:
    assert set(OPERATIONS) - {LIVE_DATA} == ROUTED_METHODS  # a live data call names its vendor, so is never routed
