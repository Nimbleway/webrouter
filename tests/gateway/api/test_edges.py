"""Edge cases a URL, a key or a mounted route could use to slip past the REST layer's checks."""

from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.api.conftest import SET, TEAM, Rig, config
from tests.gateway.api.test_refusals import refusal
from web_router_gateway.api import constants as c
from web_router_gateway.api import routes
from web_router_gateway.auth import create_virtual_key
from web_router_gateway.execution import Grant

PRIVATE_OK = {"allow_private_networks": True}


@pytest.mark.parametrize(
    "url", ["https://%65vil.com/", "https://evil%2Ecom/", "https://x.evil.com\\@ok.com/", "https://ok.com@evil.com/"]
)
async def test_a_host_parsers_read_differently_is_refused_on_every_policy(
    rig: Rig, vendor: FakeVendor, url: str
) -> None:
    async with rig.client(rig.app(config(policy={"default": PRIVATE_OK}))) as client:
        refusal(await client.post("/v1/extract", json={"urls": [url]}), 400, "invalid_request")
    assert not vendor.ledger.calls


async def test_too_many_urls_are_refused_before_any_lookup(client: httpx.AsyncClient, dns: list[str]) -> None:
    urls = [f"https://site{n}.example/" for n in range(c.MAX_URLS + 1)]
    refusal(await client.post("/v1/extract", json={"urls": urls}), 400, "invalid_request")
    assert not dns


async def test_the_grant_is_checked_before_any_url_is_resolved(rig: Rig, dns: list[str]) -> None:
    app = rig.app(grants=lambda _: Grant(SET, methods=frozenset({"search"})))
    async with rig.client(app) as client:
        body = {"urls": ["https://intranet.example/"]}
        refusal(await client.post("/v1/extract", json=body), 403, "method_not_allowed")
    assert not dns


async def test_an_unknown_backend_is_not_configured_even_with_keyless_on(rig: Rig) -> None:
    async with rig.client(rig.app(config(keyless=True))) as client:
        body = {"query": "q", "provider": "no-such-backend"}
        refusal(await client.post("/v1/search", json=body), 422, "no_backend_configured")


async def test_the_held_backends_come_from_gateway_yaml(rig: Rig, vendor: FakeVendor) -> None:
    sections: dict[str, Any] = {
        "credentials": [{"id": "a", "vendor": "vendor-a", "values": {"api_key": "env:VENDOR_A_KEY"}}],
        "credential_sets": [{"id": SET, "members": ["a"]}],
    }
    async with rig.client(rig.app(config(**sections), held=None)) as client:
        named = await client.post("/v1/search", json={"query": "q", "provider": "vendor-b"})
        auto = await client.post("/v1/search", json={"query": "q"})
    refusal(named, 422, "no_backend_configured")
    assert auto.status_code == 200 and auto.json()["provider"] == "vendor-a"


async def test_a_response_that_cannot_be_sent_is_an_internal_error(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def unsendable(*_: object) -> None:
        raise ValueError("https://signed.example/?token=secret")

    monkeypatch.setattr(routes, "_success", unsendable)
    with caplog.at_level(logging.ERROR):
        response = await client.post("/v1/search", json={"query": "q"})
    refusal(response, 500, "internal_error")
    assert "ValueError" in caplog.text and "secret" not in caplog.text


@pytest.mark.parametrize(("forwarded_for", "status"), [("10.1.2.3", 200), ("203.0.113.9", 403)])
async def test_a_range_restricted_key_is_checked_against_the_client_behind_a_trusted_proxy(
    rig: Rig, vendor: FakeVendor, forwarded_for: str, status: int
) -> None:
    token = create_virtual_key(rig.engine, team=TEAM, allowed_cidrs=("10.0.0.0/8",)).token
    proxied = config(server={"client_ip": {"mode": "forwarded", "trusted_proxies": ["127.0.0.0/8"]}})
    async with rig.client(rig.app(proxied), token) as client:
        response = await client.post("/v1/search", json={"query": "q"}, headers={"X-Forwarded-For": forwarded_for})
    assert response.status_code == status and len(vendor.ledger.calls) == (status == 200)
