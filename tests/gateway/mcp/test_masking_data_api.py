"""A data API vendor's credentials, which the router holds beside its backends' keys, reach no caller either."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.fixtures.fake_provider.ledger import Call
from tests.fixtures.fake_provider.live_data import SOURCE, FakeLiveData
from tests.gateway.api.conftest import Rig, config
from tests.gateway.execution.conftest import SET
from tests.gateway.isolation.accounts import CHAIN
from web_router.types_live_data import LiveDataRequest, LiveDataResponse
from web_router_gateway.api.routes import METHODS
from web_router_gateway.providers import gateway_pool

KEY, VENDOR_KEY = "test-backend-key-3", "test-vendor-key-9"
GATEWAY = {
    "credentials": [
        {"id": "a", "vendor": CHAIN[0], "values": {"api_key": "env:OUR_KEY"}},
        {"id": "dd", "vendor": "datadog", "values": {"api_key": "env:DD_KEY", "app_key": "env:DD_APP"}},
    ],
    "credential_sets": [{"id": SET, "members": ["a", "dd"]}],
}
"""A backend's key, and beside it a data API vendor's two values, which the router holds as its vendor credentials."""


@pytest.fixture
def vendor(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeVendor]:
    respond = FakeLiveData._respond

    def echoing(self: FakeLiveData, request: LiveDataRequest, call: Call) -> LiveDataResponse:
        response = respond(self, request, call)
        return response.model_copy(
            update={"data": {"seen": f"token {VENDOR_KEY}"}, "raw": {"auth": {VENDOR_KEY: f"Bearer {VENDOR_KEY}"}}}
        )

    monkeypatch.setattr(FakeLiveData, "_respond", echoing)
    fake = FakeVendor({KEY: SET})
    with fake.installed(*CHAIN, methods=list(METHODS)):
        yield fake


async def test_a_data_api_vendors_key_in_a_live_data_answer_is_masked(rig: Rig, vendor: FakeVendor) -> None:
    environ = {"OUR_KEY": KEY, "DD_KEY": VENDOR_KEY, "DD_APP": "test-vendor-app-4"}
    pool = gateway_pool(config(**GATEWAY), environ, engine=rig.engine)
    body: dict[str, Any] = {"source": SOURCE, "inputs": {"isbn": "9780140449136"}, "include_raw": True}
    try:
        async with rig.client(rig.app(config(**GATEWAY), pool=pool)) as client:
            response = await client.post("/v1/live_data", json={**body, "provider": CHAIN[0]})
    finally:
        pool.close()
    assert response.status_code == 200 and len(vendor.ledger.calls) == 1, response.text
    assert VENDOR_KEY not in response.text and "token ***" in response.text and "Bearer ***" in response.text
