"""Each control of the fake vendor, through the library's own router: delay, failure, disconnect, lost answers, keys."""

from __future__ import annotations

import asyncio
import time

import pytest
from tests.fixtures.fake_provider import KEYLESS, SOURCE, UNKNOWN, FakeVendor, Step

from web_router import AsyncWebRouter, WebRouter, registry
from web_router.exceptions import ProviderError


def test_failure_status_reaches_the_caller_classified(vendor: FakeVendor, router: WebRouter) -> None:
    vendor.script("vendor-a", "search", Step.fail(429))

    with pytest.raises(ProviderError) as caught:
        router.search("q", provider="vendor-a")

    assert (caught.value.status_code, caught.value.kind) == (429, "rate_limit")
    assert vendor.ledger.rows() == [("vendor-a", "search", "acct-a", "fail", 0.0)]


@pytest.mark.parametrize(("step", "charged"), [(Step.disconnect(), 0.0), (Step.lost(0.02), 0.02)])
def test_disconnect_and_lost_look_alike_to_the_caller_but_not_on_the_books(
    vendor: FakeVendor, router: WebRouter, step: Step, charged: float
) -> None:
    vendor.script("vendor-a", "answer", step)

    with pytest.raises(ProviderError, match="disconnected without sending a response"):
        router.answer("q", provider="vendor-a")

    assert vendor.ledger.rows() == [("vendor-a", "answer", "acct-a", step.fate, charged)]


def test_delay_holds_the_call(vendor: FakeVendor, router: WebRouter) -> None:
    vendor.script("vendor-a", "search", Step.ok(delay_s=0.05))

    started = time.monotonic()
    router.search("q", provider="vendor-a")

    assert time.monotonic() - started >= 0.05


async def test_async_delays_overlap_on_one_loop(vendor: FakeVendor, arouter: AsyncWebRouter) -> None:
    vendor.script("vendor-a", "search", Step.ok(delay_s=0.2), Step.ok(delay_s=0.2))

    started = time.monotonic()
    await asyncio.gather(arouter.search("one", provider="vendor-a"), arouter.search("two", provider="vendor-a"))

    assert time.monotonic() - started < 0.35
    assert sorted(call.subject for call in vendor.ledger.calls) == ["one", "two"]


def test_aliases_book_keyless_and_unknown_keys_without_the_key(vendor: FakeVendor) -> None:
    WebRouter(use_environment=False).search("q", provider="vendor-a")
    stranger = WebRouter(provider_config={"vendor-a": {"api_key": "not-a-known-key"}}, use_environment=False)
    stranger.search("q", provider="vendor-a")

    assert [call.alias for call in vendor.ledger.calls] == [KEYLESS, UNKNOWN]
    assert "not-a-known-key" not in repr(vendor.ledger.calls)


def test_every_short_method_is_booked_in_call_order(vendor: FakeVendor, router: WebRouter) -> None:
    vendor.script("vendor-b", "extract", Step.ok(0.001))
    vendor.script("vendor-a", "live_data", Step.ok(0.03))

    router.extract("https://example.com/p", provider="vendor-b")
    router.answer("q", provider="vendor-a")
    router.live_data(SOURCE, {"url": "https://example.com/p"}, provider="vendor-a")

    assert vendor.ledger.rows() == [
        ("vendor-b", "extract", "acct-b", "ok", 0.001),
        ("vendor-a", "answer", "acct-a", "ok", 0.0),
        ("vendor-a", "live_data", "acct-a", "ok", 0.03),
    ]
    assert [call.attempt_id for call in vendor.ledger.calls] == ["att-0001", "att-0002", "att-0003"]


def test_scripts_play_in_order_and_unplayed_steps_show(vendor: FakeVendor, router: WebRouter) -> None:
    vendor.script("vendor-a", "search", Step.ok(0.1), Step.ok(0.2), Step.ok(0.3))

    router.search("q", provider="vendor-a")
    router.search("q", provider="vendor-a")

    assert [call.charge_usd for call in vendor.ledger.calls] == [0.1, 0.2]
    assert vendor.pending() == {("vendor-a", "search"): 1}


def test_installed_leaves_the_registry_as_it_found_it(vendor: FakeVendor) -> None:
    fake = FakeVendor()
    with fake.installed("vendor-c", methods=["search"]):
        assert registry.is_custom("search", "vendor-c")
        assert not registry.is_custom("extract", "vendor-c")
    assert not registry.is_custom("search", "vendor-c")
    with pytest.raises(ValueError, match="already registered"), fake.installed("vendor-a"):
        pass
    assert registry.is_custom("search", "vendor-a")


def test_live_data_catalogue_pages_and_refuses_unknown_names(vendor: FakeVendor, router: WebRouter) -> None:
    assert [s.name for s in router.live_data_sources(provider="vendor-a").sources] == [SOURCE]
    assert router.live_data_sources(provider="vendor-a", offset=1).sources == []
    with pytest.raises(ProviderError) as caught:
        router.live_data_source("no_such_source", provider="vendor-a")
    assert caught.value.status_code == 404
    assert vendor.ledger.calls == ()
