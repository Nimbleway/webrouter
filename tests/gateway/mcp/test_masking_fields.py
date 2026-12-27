"""A credential that spells a word of the answer's own schema masks the text, never the schema, on every method."""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict

from tests.fixtures.fake_provider import FakeVendor
from tests.fixtures.fake_provider.live_data import SOURCE
from tests.gateway.api.conftest import Rig, config
from tests.gateway.execution.conftest import SET
from tests.gateway.isolation.accounts import CHAIN, auto_tries_chain
from tests.gateway.mcp.conftest import call
from tests.gateway.mcp.test_calls import spends
from web_router.mcp import masking
from web_router.types import SearchResponse, SearchResult
from web_router.types_live_data import LiveDataResponse, LiveDataSource
from web_router.types_options import SafeSearchRecord
from web_router_gateway.api.routes import METHODS
from web_router_gateway.execution.masking import masked
from web_router_gateway.providers import gateway_pool

WORDS = ["search", "data"]
"""A field's whole name, or a word inside one (``safe_search``, ``data_apis``), each a credential below."""

BODIES: dict[str, dict[str, Any]] = {
    "search": {"query": "q"},
    "extract": {"urls": ["https://docs.example/a"]},
    "answer": {"query": "q"},
    "live_data": {"source": SOURCE, "inputs": {"isbn": "9780140449136"}},
}


KEPT = {"search": "results", "extract": "documents", "answer": "answer", "live_data": "records"}
"""A field each answer fills, which a masked field name would have emptied."""


@pytest.fixture(params=WORDS)
def word(request: pytest.FixtureRequest) -> str:
    return str(request.param)


@pytest.fixture
def vendor(word: str, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeVendor]:
    auto_tries_chain(monkeypatch.setattr)
    fake = FakeVendor({word: SET})
    with fake.installed(*CHAIN, methods=list(METHODS)):
        yield fake


@pytest.mark.parametrize("method", list(BODIES))
async def test_a_credential_that_spells_a_field_keeps_every_answer(
    rig: Rig, vendor: FakeVendor, word: str, method: str
) -> None:
    gateway = {
        "credentials": [{"id": "a", "vendor": CHAIN[0], "values": {"api_key": "env:OUR_KEY"}}],
        "credential_sets": [{"id": SET, "members": ["a"]}],
    }
    pool = gateway_pool(config(**gateway), {"OUR_KEY": word}, engine=rig.engine)
    try:
        async with rig.client(rig.app(config(**gateway), pool=pool)) as client:
            rest = await client.post(
                f"/v1/{method}", json={**BODIES[method], "provider": CHAIN[0], "include_raw": True}
            )
            mcp = None if method == "live_data" else await call(client, method, BODIES[method])
    finally:
        pool.close()
    assert rest.status_code == 200 and rest.json()[KEPT[method]], rest.text
    assert mcp is None or mcp["isError"] is False, json.dumps(mcp)
    assert len(spends(rig)) == len(vendor.ledger.calls) == (1 if mcp is None else 2)


def _masking(**settings: str) -> Any:
    return SimpleNamespace(_config={CHAIN[0]: {"api_key": "k7", **settings}}, _vendor_credentials=None)


def _titled(*titles: str) -> SearchResponse:
    results = [SearchResult(url="https://x.example/", title=title) for title in titles]
    return SearchResponse(provider=CHAIN[0], query="q", results=results)


def test_a_key_set_or_changed_after_an_answer_is_masked_in_the_next(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("TAVILY_API_KEY", raising=False)
    router: Any = SimpleNamespace(_config={}, _vendor_credentials=None)
    assert masked(_titled("news"), router) == _titled("news")
    for key in ("fake-key-set-0001", "fake-key-changed-0002"):
        monkeypatch.setenv("TAVILY_API_KEY", key)
        assert masked(_titled(f"invalid {key}"), router).results[0].title == "invalid ***"


def test_the_credentials_are_listed_once_for_a_whole_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    """Listing them reads every credential variable the catalog names, too slow to repeat for each field."""
    listed, real = [], masking.configured_secrets
    monkeypatch.setattr(masking, "configured_secrets", lambda: listed.append(1) or real())
    record = SafeSearchRecord(requested="strict", vendor_level="high", sent="x", confirmed=None)
    answer = _titled("a fake-key-0001", "b fake-key-0001").model_copy(update={"safe_search": record})
    out = masked(answer, _masking(api_key="fake-key-0001"))
    assert [result.title for result in out.results] == ["a ***", "b ***"] and len(listed) == 1


def test_a_secret_used_as_a_key_inside_a_payload_is_still_masked() -> None:
    response = SearchResponse(provider=CHAIN[0], query="q", raw={"k7": {"nested": {"k7": "k7"}}})
    assert json.loads(masked(response, _masking()).model_dump_json())["raw"] == {"***": {"nested": {"***": "***"}}}


def test_only_a_published_choice_is_kept_and_any_other_value_that_no_longer_fits_is_emptied() -> None:
    """A fixed-choice field keeps a published choice; a value outside them, or a date, never comes back unmasked."""
    kept = SearchResponse(provider=CHAIN[0], query="q", index="news")
    outside = SearchResponse.model_construct(provider=CHAIN[0], query="q", index="k7", results=[], data_apis=[])
    dated = LiveDataSource(provider=CHAIN[0], name=SOURCE, created_at=datetime(2024, 5, 1, tzinfo=UTC))
    assert masked(kept, _masking(zone="news")).index == "news"
    assert masked(outside, _masking()).index != "k7"
    assert masked(dated, _masking(zone="2024")).created_at is None


def test_a_nested_record_keeps_its_own_field_names_and_masks_its_values() -> None:
    record = SafeSearchRecord(requested="strict", vendor_level="k7", sent="x", confirmed=None)
    response = SearchResponse(provider=CHAIN[0], query="q", safe_search=record)
    assert masked(response, _masking(zone="sent")).safe_search == record.model_copy(update={"vendor_level": "***"})


class _Sdk(BaseModel):
    """A vendor SDK's object a provider left in a free-form payload: open to any field, one required date."""

    model_config = ConfigDict(extra="allow")
    when: datetime


@pytest.mark.parametrize("listed", [False, True])
def test_a_model_inside_a_payload_is_masked_as_payload(listed: bool) -> None:
    sdk = _Sdk(when=datetime(2024, 5, 1, tzinfo=UTC), token="k7", k7="seen")  # type: ignore[call-arg]
    response = LiveDataResponse(provider=CHAIN[0], source=SOURCE, raw=[sdk] if listed else sdk)
    served = masked(response, _masking(zone="2024")).model_dump_json()
    assert "k7" not in served and "2024" not in served and '"***":"seen"' in served
