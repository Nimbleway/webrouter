"""No credential value the Gateway resolved for its pool reaches a caller, wherever gateway.yaml read it from."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote

import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.fixtures.fake_provider.live_data import SOURCE, FakeLiveData
from tests.fixtures.fake_provider.providers import FakeExtract
from tests.gateway.api.conftest import Rig, config
from tests.gateway.execution.conftest import SET
from tests.gateway.isolation.accounts import CHAIN, auto_tries_chain
from tests.gateway.mcp.conftest import call
from tests.gateway.secrets.helpers import KEY_VARIABLE, new_key, store_credential
from web_router.types import ExtractRequest, ExtractResponse, SearchResponse, SearchResult
from web_router.types_live_data import LiveDataSource
from web_router_gateway.api.routes import METHODS
from web_router_gateway.execution import Grant
from web_router_gateway.execution.masking import masked
from web_router_gateway.providers import gateway_pool
from web_router_gateway.secrets import bootstrap

KEY, NEXT = "test-key+with/odd=chars&1", "test-key-replaced-2"
URLS = ["https://docs.example/a"]
MASTER = {KEY_VARIABLE: new_key()}


@pytest.fixture
def vendor(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeVendor]:
    auto_tries_chain(monkeypatch.setattr)
    fake = FakeVendor({KEY: SET, NEXT: SET})
    with fake.installed(*CHAIN, methods=list(METHODS)):
        yield fake


@pytest.fixture
def echoed(monkeypatch: pytest.MonkeyPatch) -> list[Callable[[], Any]]:
    """The backend echoes the key it was called with in its page text and raw payload, plain and URL-encoded."""
    answer, during = FakeExtract._answer, []

    def echoing(self: FakeExtract, request: ExtractRequest, urls: list[str], call: Any) -> ExtractResponse:
        for step in during:
            step()
        key = self.api_key or ""
        response = answer(self, request, urls, call)
        docs = [doc.model_copy(update={"content": f"{doc.content} invalid key {key}"}) for doc in response.documents]
        raw = [{"echo": f"Bearer {key}", "next": f"https://x.example/?api_key={quote(key, safe='')}"}]
        return response.model_copy(update={"documents": docs, "raw": raw})

    monkeypatch.setattr(FakeExtract, "_answer", echoing)
    return during


def _sourced(source: str, tmp_path: Path) -> tuple[dict[str, Any], dict[str, str]]:
    """gateway.yaml's credential for ``vendor-a``, read from ``source``, and the environment it is read from."""
    secret = tmp_path / "vendor-a-key"
    secret.write_text(KEY)
    values = {
        "standard variable": "env:TAVILY_API_KEY",
        "custom variable": "env:OUR_KEY",
        "file": f"file:{secret}",
    }
    environ = {"TAVILY_API_KEY": KEY, "OUR_KEY": KEY, **MASTER}
    credential: dict[str, Any] = {"id": "a", "vendor": CHAIN[0]}
    credential.update({"stored": True} if source == "stored row" else {"values": {"api_key": values[source]}})
    sets = [{"id": SET, "members": ["a"]}]
    return {
        "credentials": [credential],
        "credential_sets": sets,
        "secrets": {"master_key": f"env:{KEY_VARIABLE}"},
    }, environ


async def _both(rig: Rig, app: Any) -> str:
    """What a caller sees of one extract over REST, raw included, and over MCP, ``fetch_raw`` included."""
    async with rig.client(app) as client:
        rest = await client.post("/v1/extract", json={"urls": URLS, "provider": CHAIN[0], "include_raw": True})
        shaped = await call(client, "extract", {"urls": URLS})
        raw = await call(client, "fetch_raw", {"handle": shaped["structuredContent"]["handle"]})
    assert rest.status_code == 200 and not shaped["isError"] and not raw["isError"], rest.text
    return "\n".join((rest.text, json.dumps(shaped), json.dumps(raw)))


@pytest.mark.parametrize("source", ["standard variable", "custom variable", "file", "stored row"])
async def test_a_key_the_backend_echoes_reaches_no_caller(
    rig: Rig, vendor: FakeVendor, echoed: list[Any], tmp_path: Path, source: str
) -> None:
    gateway, environ = _sourced(source, tmp_path)
    if source == "stored row":
        store_credential(bootstrap(rig.engine, config(**gateway), environ), "a", {"api_key": KEY})
    pool = gateway_pool(config(**gateway), environ, engine=rig.engine)
    try:
        seen = await _both(rig, rig.app(config(**gateway), pool=pool))
    finally:
        pool.close()
    assert len(vendor.ledger.calls) == 2
    assert KEY not in seen and quote(KEY, safe="") not in seen and "invalid key ***" in seen.replace("\\", "")


async def test_a_key_replaced_mid_call_masks_the_key_that_call_used(
    rig: Rig, vendor: FakeVendor, echoed: list[Any], tmp_path: Path
) -> None:
    gateway, environ = _sourced("stored row", tmp_path)
    vault = bootstrap(rig.engine, config(**gateway), environ)
    store_credential(vault, "a", {"api_key": KEY})
    echoed.append(lambda: store_credential(vault, "a", {"api_key": NEXT}))
    pool = gateway_pool(config(**gateway), environ, engine=rig.engine)
    try:
        async with rig.client(rig.app(config(**gateway), pool=pool)) as client:
            body = {"urls": URLS, "provider": CHAIN[0], "include_raw": True}
            first, second = [await client.post("/v1/extract", json=body) for _ in range(2)]
    finally:
        pool.close()
    assert [one.alias for one in vendor.ledger.calls] == [SET, SET]
    assert first.status_code == second.status_code == 200, first.text
    assert KEY not in first.text and NEXT not in second.text and quote(KEY, safe="") not in first.text
    assert "invalid key ***" in first.text and "invalid key ***" in second.text


async def test_two_callers_at_once_each_mask_their_own_key(
    rig: Rig, vendor: FakeVendor, echoed: list[Any], tmp_path: Path
) -> None:
    together = asyncio.Barrier(2)
    gateway: dict[str, Any] = {
        "credentials": [
            {"id": "a", "vendor": CHAIN[0], "values": {"api_key": "env:FIRST"}},
            {"id": "b", "vendor": CHAIN[0], "values": {"api_key": "env:SECOND"}},
        ],
        "credential_sets": [{"id": SET, "members": ["a"]}, {"id": "other", "members": ["b"]}],
    }
    pool = gateway_pool(config(**gateway), {"FIRST": KEY, "SECOND": NEXT})

    async def run(credential_set: str) -> str:
        app = rig.app(config(**gateway), pool=pool, grants=lambda _: Grant(credential_set))
        async with rig.client(app) as client:
            await together.wait()
            body = {"urls": URLS, "provider": CHAIN[0], "include_raw": True}
            return (await client.post("/v1/extract", json=body)).text

    try:
        first, second = await asyncio.gather(run(SET), run("other"))
    finally:
        pool.close()
    assert KEY not in first and NEXT not in second and "invalid key ***" in first and "invalid key ***" in second


def test_a_short_setting_that_names_a_fixed_choice_keeps_the_field_and_masks_the_text() -> None:
    """A setting is masked as a whole word, however short; a field with fixed choices keeps its value."""
    router = SimpleNamespace(_config={CHAIN[0]: {"api_key": "k7", "zone": "news"}}, _vendor_credentials=None)
    found = SearchResult(url="https://x.example/news/1", title="k7 news today", extra={"seen": ("k7",)})
    response = SearchResponse(provider=CHAIN[0], query="latest", index="news", results=[found])
    out = masked(response, router)  # type: ignore[arg-type]
    assert out.index == "news" and out.results[0].title == "*** *** today" and "k7" not in out.model_dump_json()


@pytest.mark.parametrize("path", ["/v1/live_data/sources", f"/v1/live_data/sources/{SOURCE}"])
async def test_a_live_data_source_read_masks_the_key_too(
    rig: Rig, vendor: FakeVendor, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, path: str
) -> None:
    def echoing(self: FakeLiveData) -> LiveDataSource:
        return LiveDataSource(provider=self.name, name=SOURCE, raw={"echo": f"Bearer {self.api_key}"})

    monkeypatch.setattr(FakeLiveData, "_source", echoing)
    gateway, environ = _sourced("custom variable", tmp_path)
    pool = gateway_pool(config(**gateway), environ, engine=rig.engine)
    try:
        async with rig.client(rig.app(config(**gateway), pool=pool)) as client:
            response = await client.get(path, params={"provider": CHAIN[0], "include_raw": "true"})
    finally:
        pool.close()
    assert response.status_code == 200 and "Bearer ***" in response.text, response.text
    assert KEY not in response.text and len(vendor.ledger.calls) == 1
