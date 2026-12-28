"""The library calling a real ``up`` process over the fake vendor, beside direct calls in the caller's own process."""

from __future__ import annotations

import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.server.conftest import Up
from web_router import AsyncWebRouter, GatewayError, WebRouter


async def test_a_denied_key_and_a_stopped_gateway_never_become_a_direct_call(serving: Up) -> None:
    vendor = FakeVendor()
    url = f"http://127.0.0.1:{serving.env['WEB_ROUTER_GATEWAY_PORT']}"
    with (
        vendor.installed("vendor-a"),
        WebRouter("vendor-a") as direct,
        WebRouter("vendor-a", gateway_url=url, api_key=serving.token) as remote,
        WebRouter("vendor-a", gateway_url=url, api_key=serving.restricted) as restricted,
    ):
        assert remote.search("remote").provider == "vendor-a"
        async with AsyncWebRouter("vendor-a", gateway_url=url, api_key=serving.token) as aremote:
            assert (await aremote.search("remote", vendor="vendor-a")).vendor == "vendor-a"
        with pytest.raises(GatewayError) as denied:
            restricted.search("remote")
        assert denied.value.code == "ip_not_allowed" and denied.value.request_id
        serving.process.kill()
        serving.process.communicate()
        with pytest.raises(GatewayError) as stopped:
            remote.search("remote")
        assert stopped.value.code == "unreachable"
        assert not vendor.ledger.calls, "every call so far was the Gateway's to make"
        assert direct.search("direct").results
        assert len(vendor.ledger.calls) == 1
