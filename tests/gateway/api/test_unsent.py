"""A call refused before any backend is called answers with what is wrong and leaves its retry key free."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.fixtures.fake_provider.providers import FakeSearch
from tests.gateway.api.conftest import HOLDS_A, SET, Rig, config
from tests.gateway.api.test_refusals import refusal
from tests.gateway.isolation.accounts import CHAIN, keys
from web_router.constants import NORMALIZED_PARAMETERS
from web_router.routing import AttemptResult
from web_router_gateway.execution.dispatch import unsent
from web_router_gateway.providers import gateway_pool

HOLDS_JINA: dict[str, Any] = {
    "credentials": [{"id": "j", "vendor": "jina", "values": {"api_key": "env:JINA_TEST_KEY"}}],
    "credential_sets": [{"id": SET, "members": ["j"]}],
}
"""A set holding one extract backend, which writes no answers."""
SEARCH, EXTRACT, ANSWER = {"query": "q"}, {"urls": ["https://docs.example/a"]}, {"query": "q"}


async def test_a_parameter_the_backend_does_not_map_is_a_400_and_its_retry_key_stays_free(
    client: httpx.AsyncClient, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(FakeSearch, "supported_parameters", NORMALIZED_PARAMETERS - {"country"})
    body, key = {"query": "q", "country": "US", "provider": "vendor-a"}, {"Idempotency-Key": "unsent-1"}
    refusal(await client.post("/v1/search", json=body, headers=key), 400, "unsupported_parameter")
    refusal(await client.post("/v1/search", json=body, headers=key), 400, "unsupported_parameter")
    assert not vendor.ledger.calls


async def test_auto_with_an_option_no_backend_takes_is_a_400_like_a_named_backend(
    client: httpx.AsyncClient, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch
) -> None:
    body = {"query": "q", "country": "US"}
    assert (await client.post("/v1/search", json=body)).status_code == 200, "control: a backend takes the option"
    sent = len(vendor.ledger.calls)
    monkeypatch.setattr(FakeSearch, "supported_parameters", NORMALIZED_PARAMETERS - {"country"})
    refusal(await client.post("/v1/search", json=body), 400, "unsupported_parameter")
    assert len(vendor.ledger.calls) == sent, "no backend was called"


@pytest.mark.parametrize(
    ("method", "body", "holds"),
    [
        ("search", SEARCH, HOLDS_A),
        ("extract", EXTRACT, HOLDS_A),
        ("answer", ANSWER, HOLDS_JINA),
        ("search", {**SEARCH, "country": "US"}, HOLDS_A),  # an option set changes nothing here
    ],
)
async def test_auto_with_no_backend_in_the_set_for_the_method_is_a_422(
    rig: Rig, vendor: FakeVendor, method: str, body: dict[str, Any], holds: dict[str, Any]
) -> None:
    pool = gateway_pool(config(**holds), {"VENDOR_A_KEY": keys(SET, 1)[CHAIN[0]], "JINA_TEST_KEY": "unused"})
    try:
        async with rig.client(rig.app(config(**holds), pool=pool)) as client:
            refusal(await client.post(f"/v1/{method}", json=body), 422, "no_backend_configured")
    finally:
        pool.close()
    assert not vendor.ledger.calls


def test_a_call_is_unsent_only_if_every_attempt_was_refused_before_its_backend() -> None:
    """``auto`` drops a member that lacks a parameter before trying it, so only a unit can mix the two kinds."""
    refused, sent = attempt("vendor-a", "UnsupportedParameterError"), attempt("vendor-b", "503")
    assert unsent([refused]) and not unsent([refused, sent]) and not unsent([])


def attempt(provider: str, error: str) -> AttemptResult:
    return AttemptResult(
        id=f"search:{provider}",
        tool="search",
        provider=provider,
        mode=None,
        charged_usd=0.0,
        est_cost_usd=None,
        seconds=0.0,
        error=error,
    )
