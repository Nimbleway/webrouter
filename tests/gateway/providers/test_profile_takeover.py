"""A router name an application registered itself counts as a network router, whatever the library builds under it."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest
from pydantic import ValidationError

from tests.gateway.providers.test_profiles import FREE, _config
from web_router.routing.registry import register_router, unregister_router
from web_router_gateway.config.routers import router_arguments
from web_router_gateway.constants_providers import MSG_EXTERNAL_ROUTERS_OFF
from web_router_gateway.providers.profiles import profile_refusal
from web_router_gateway.routing import PRICED_ROUTER

TAKEN = [
    ("optimize_for", {"router": "optimize_for", "options": {"optimize_for": "cost"}}),
    ("fallback", {"router": "fallback", "options": {"routers": ["rules"]}}),
    ("auto", {"router": "fallback", "options": {"routers": ["rules", "auto"]}}),
]


@pytest.fixture
def taken(request: pytest.FixtureRequest) -> Iterator[dict[str, Any]]:
    """The profile, with an application's own router registered under ``name``."""
    name, profile = request.param
    register_router(name, lambda **_: lambda request: None)
    yield profile
    unregister_router(name)


def _priced(profile: dict[str, Any]) -> dict[str, Any]:
    """The price on the router the application registered: the profile's own, or the auto member's."""
    members = profile["options"].get("routers", [])
    if "auto" not in members:
        return profile | {"options": profile["options"] | FREE}
    return profile | {"options": {"routers": [one if one != "auto" else {"name": "auto", **FREE} for one in members]}}


@pytest.mark.parametrize("taken", TAKEN, indirect=True, ids=[name for name, _ in TAKEN])
def test_a_local_name_a_registered_factory_took_over_may_decide_anywhere(taken: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="needs decision_cost_usd"):
        _config(taken, external=True)
    assert profile_refusal(_config(taken), "p") == MSG_EXTERNAL_ROUTERS_OFF
    assert profile_refusal(_config(_priced(taken), external=True), "p") is None


@pytest.mark.parametrize("taken", [TAKEN[1]], indirect=True, ids=["fallback"])
@pytest.mark.usefixtures("taken")
def test_a_fallback_an_application_registered_is_given_its_options_as_written() -> None:
    options = {"routers": ["remote", {"name": "rules", **FREE}], **FREE}
    assert router_arguments("fallback", options, "k")["router_config"] == {"routers": options["routers"]}


@pytest.mark.parametrize("taken", TAKEN[:2], indirect=True, ids=[name for name, _ in TAKEN[:2]])
def test_a_local_name_an_application_registered_is_held_as_a_priced_decider(taken: dict[str, Any]) -> None:
    built = router_arguments(taken["router"], taken["options"] | {"decision_cost_usd": 0.01}, None)
    assert built["router"] == PRICED_ROUTER
