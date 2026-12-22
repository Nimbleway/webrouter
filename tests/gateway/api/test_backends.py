"""Only held backends run unless keyless is on, and a backend that fetches from the Gateway's own host never runs."""

from __future__ import annotations

from typing import Any

import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.api.conftest import SET, Rig, config
from tests.gateway.api.test_refusals import refusal
from web_router.constants import DELEGATING_PROVIDERS, EXTRACT_ENV_BY_PROVIDER
from web_router.providers._pinning import split_pin
from web_router.routing import Attempt
from web_router.types import ExtractRequest, provider_name
from web_router_gateway.api.backends import ServedGrant, held_backends, serving
from web_router_gateway.api.constants import LOCAL_FETCH_BACKENDS
from web_router_gateway.auth import Plane, Principal
from web_router_gateway.execution import ExecutionError, Grant
from web_router_gateway.execution.grants import backend

HOSTED_KEYLESS = frozenset({"jina"})
"""Keyless extract backends whose vendor fetches the page on its own network."""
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


@pytest.mark.parametrize("provider", [*LOCAL_FETCH_BACKENDS, "LITEPARSE", "extract:obscura"])
async def test_keyless_on_still_never_runs_a_local_fetch(rig: Rig, provider: str) -> None:
    async with rig.client(rig.app(config(keyless=True))) as client:
        body = {"urls": ["https://docs.example/"], "provider": provider}
        refusal(await client.post("/v1/extract", json=body), 422, "no_backend_configured")


def test_the_admit_hook_refuses_unheld_and_local_backends() -> None:
    grant = serving(lambda _: Grant(SET), config(), lambda _: frozenset({"vendor-a", "liteparse"}))(PRINCIPAL)
    assert [grant.admit(attempt(name)) for name in ("vendor-a", "vendor-b", "liteparse")] == [True, False, False]


def test_keyless_on_admits_any_backend_but_a_local_fetch() -> None:
    grant = serving(lambda _: Grant(SET), config(keyless=True), lambda _: frozenset())(PRINCIPAL)
    names = ("jina", *LOCAL_FETCH_BACKENDS, "LiteParse", "extract:youtube-captions")
    assert [grant.admit(attempt(name)) for name in names] == [True] + [False] * (len(names) - 1)


def test_every_keyless_extract_backend_is_hosted_or_refused_as_a_local_fetch() -> None:
    """A keyless extract backend the library adds must be sorted here: a vendor's network, or this host's."""
    keyless = {name for name, variables in EXTRACT_ENV_BY_PROVIDER.items() if not variables}
    assert keyless - DELEGATING_PROVIDERS - HOSTED_KEYLESS == LOCAL_FETCH_BACKENDS


@pytest.mark.parametrize("spelling", ["exa", "EXA", "exa:exa-instant", "search:exa:exa-instant"])
def test_any_spelling_of_a_backend_meets_the_same_checks(spelling: str) -> None:
    def served(providers: frozenset[str]) -> ServedGrant:
        grant = serving(lambda _: Grant(SET, providers=providers), config(), lambda _: frozenset({"exa"}))(PRINCIPAL)
        assert isinstance(grant, ServedGrant)
        return grant

    assert backend(spelling) == split_pin(provider_name(spelling))[0], "read as the library reads it"
    served(frozenset({"exa"})).check("search", spelling)
    assert served(frozenset({"exa"})).admit(attempt(spelling))
    with pytest.raises(ExecutionError):
        served(frozenset({"tavily"})).check("search", spelling)
    assert not served(frozenset({"tavily"})).admit(attempt(spelling))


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
