"""Only held backends run unless keyless is on, and a backend that fetches from the Gateway's own host never runs."""

from __future__ import annotations

from typing import Any

import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.api.conftest import SET, Rig, config
from tests.gateway.api.test_refusals import refusal
from web_router.routing import Attempt
from web_router.types import ExtractRequest
from web_router_gateway.api.backends import ServedGrant, held_backends, serving
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.execution import Grant

PRINCIPAL = Principal(Plane.DATA, "kidserved0001", "research", None, None, frozenset())


def attempt(provider: str) -> Attempt:
    return Attempt(tool="extract", provider=provider, request=ExtractRequest(urls=["https://docs.example/"]))


@pytest.mark.parametrize("provider", ["jina", "liteparse"])
async def test_a_named_backend_the_set_does_not_hold_is_refused_with_422(
    rig: Rig, vendor: FakeVendor, provider: str
) -> None:
    async with rig.client(rig.app()) as client:
        response = await client.post("/v1/extract", json={"urls": ["https://docs.example/"], "provider": provider})
    refusal(response, 422, "no_backend_configured")
    assert not vendor.ledger.calls


async def test_keyless_on_still_never_runs_a_local_fetch(rig: Rig) -> None:
    async with rig.client(rig.app(config(keyless=True))) as client:
        body = {"urls": ["https://docs.example/"], "provider": "liteparse"}
        refusal(await client.post("/v1/extract", json=body), 422, "no_backend_configured")


def test_the_admit_hook_refuses_unheld_and_local_backends() -> None:
    grant = serving(lambda _: Grant(SET), config(), lambda _: frozenset({"vendor-a", "liteparse"}))(PRINCIPAL)
    assert [grant.admit(attempt(name)) for name in ("vendor-a", "vendor-b", "liteparse")] == [True, False, False]


def test_keyless_on_admits_any_backend_but_a_local_fetch() -> None:
    grant = serving(lambda _: Grant(SET), config(keyless=True), lambda _: frozenset())(PRINCIPAL)
    assert [grant.admit(attempt(name)) for name in ("jina", "liteparse")] == [True, False]


def test_the_grant_keeps_its_own_limits() -> None:
    base = Grant(SET, methods=frozenset({"extract"}), providers=frozenset({"vendor-a"}), max_cost_micros=9)
    grant = serving(lambda _: base, config(), lambda _: frozenset({"vendor-a", "vendor-b"}))(PRINCIPAL)
    assert isinstance(grant, ServedGrant) and grant.max_cost_micros == 9
    assert [grant.admit(attempt(name)) for name in ("vendor-a", "vendor-b")] == [True, False]


def test_held_backends_are_read_from_each_sets_credentials() -> None:
    sections: dict[str, Any] = {
        "credentials": [
            {"id": "tav", "vendor": "tavily", "values": {"api_key": "env:TAVILY_API_KEY"}},
            {"id": "exa", "vendor": "exa", "values": {"api_key": "env:EXA_API_KEY"}},
        ],
        "credential_sets": [{"id": "both", "members": ["tav", "exa"]}, {"id": "one", "members": ["exa"]}],
    }
    held = held_backends(config(**sections))
    assert (held("both"), held("one"), held("missing")) == ({"tavily", "exa"}, {"exa"}, frozenset())
