"""A backend may be named in any case and pinned to one of its modes, and the key's grant holds every spelling."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.api.conftest import HOLDS_A, PRICES, SET, Rig, config
from tests.gateway.api.test_refusals import refusal
from web_router.modes import Tier
from web_router.routing import PriceSnapshot
from web_router.types import SearchRequest
from web_router_gateway.execution import Grant
from web_router_gateway.providers import Route, RouterPool

TURBO = "vendor-a-turbo"


@pytest.fixture
def modes(rig: Rig, monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """``vendor-a``'s search declares mode :data:`TURBO`; returns the mode of each search it is sent."""
    with rig.pool.lease(Route(SET)) as router:
        provider = type(router.get_provider("vendor-a"))
    sent: list[str | None] = []
    serve = provider._asearch

    async def recorded(self: Any, request: SearchRequest) -> Any:
        sent.append(request.mode)
        return await serve(self, request)

    monkeypatch.setattr(provider, "tiers", {TURBO: Tier()})
    monkeypatch.setattr(provider, "_asearch", recorded)
    return sent


@pytest.fixture
async def priced(rig: Rig) -> Any:
    snapshot = PriceSnapshot(version="test-prices-modes", overrides={**PRICES, ("search", "vendor-a", TURBO): 0.003})
    async with rig.client(rig.app(prices=lambda: snapshot)) as client:
        yield client


@pytest.mark.parametrize(
    ("provider", "mode"), [("VENDOR-A", None), (f"vendor-a:{TURBO}", TURBO), (f"SEARCH:Vendor-A:{TURBO}", TURBO)]
)
async def test_a_held_backend_answers_in_any_spelling_and_its_vendor_gets_the_mode(
    priced: httpx.AsyncClient, modes: list[str | None], provider: str, mode: str | None
) -> None:
    response = await priced.post("/v1/search", json={"query": "q", "provider": provider})
    assert response.status_code == 200 and response.json()["provider"] == "vendor-a", response.text
    assert modes == [mode]


@pytest.mark.parametrize("provider", ["vendor-a:turbo", f"answer:vendor-a:{TURBO}", "auto:fast", "answer:auto"])
async def test_a_mode_or_method_the_backend_lacks_is_a_400(
    priced: httpx.AsyncClient, modes: list[str | None], vendor: FakeVendor, provider: str
) -> None:
    refusal(await priced.post("/v1/search", json={"query": "q", "provider": provider}), 400, "invalid_request")
    assert not vendor.ledger.calls


async def test_a_pinned_id_of_a_backend_the_set_lacks_is_a_422(
    rig: Rig, vendor: FakeVendor, held_pool: RouterPool[Any, Any]
) -> None:
    async with rig.client(rig.app(config(**HOLDS_A), pool=held_pool)) as client:
        response = await client.post("/v1/search", json={"query": "q", "provider": "search:vendor-b:vendor-b-x"})
    refusal(response, 422, "no_backend_configured")
    assert not vendor.ledger.calls


@pytest.mark.parametrize("provider", ["vendor-b", "VENDOR-B", "vendor-b:x", "search:vendor-b"])
async def test_a_key_allowed_one_backend_is_refused_any_spelling_of_another(
    rig: Rig, vendor: FakeVendor, provider: str
) -> None:
    app = rig.app(grants=lambda _: Grant(SET, providers=frozenset({"vendor-a"})))
    async with rig.client(app) as client:
        response = await client.post("/v1/search", json={"query": "q", "provider": provider})
    refusal(response, 403, "vendor_not_allowed")
    assert not vendor.ledger.calls
