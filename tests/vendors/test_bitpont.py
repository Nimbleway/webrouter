"""Wallet-free quote examples use different scales for the two amounts."""

from __future__ import annotations

import pytest

from web_router.exceptions import UnsupportedParameterError
from web_router.vendors.catalog import builtin_catalog
from web_router.vendors.plan import plan_endpoint


@pytest.mark.parametrize(
    ("route", "path", "amount"),
    [
        ("swap", "/api/v1/agent/swap/network-quote", "0.1"),
        ("bridge", "/api/v1/agent/bridge/quote", "100000000"),
    ],
)
def test_quote_keeps_the_documented_amount_string(route: str, path: str, amount: str) -> None:
    catalog = builtin_catalog()
    endpoint = catalog.endpoint(f"bitpont.{route}.quote")
    inputs = {key: param.example for key, param in endpoint.params.items()}
    plan = plan_endpoint(catalog.vendor("bitpont"), endpoint, inputs)

    assert endpoint.kind == "read"
    assert endpoint.path == path
    assert plan.body == inputs
    assert plan.body["amount"] == amount
    assert plan.body["slippageBps"] == 50


@pytest.mark.parametrize("extra", [{"network": "base"}, {"wallet": "0x1234"}])
def test_swap_rejects_inputs_outside_the_solana_preview(extra: dict[str, str]) -> None:
    catalog = builtin_catalog()
    endpoint = catalog.endpoint("bitpont.swap.quote")
    inputs = {key: param.example for key, param in endpoint.params.items()}
    with pytest.raises(UnsupportedParameterError):
        plan_endpoint(catalog.vendor("bitpont"), endpoint, {**inputs, **extra})
