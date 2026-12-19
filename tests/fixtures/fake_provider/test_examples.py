"""The two worked examples later suites copy: a fallback, and a response lost after the vendor charged for it."""

from __future__ import annotations

from typing import Any

from tests.fixtures.fake_provider import Call, FakeVendor, Step

from web_router import WebRouter


def _no_key_in(keys: dict[str, str], *values: Any) -> None:
    text = " ".join(repr(v) for v in values)
    assert not [key for key in keys if key in text]


def test_fallback_books_the_refusal_then_the_answer(
    vendor: FakeVendor, router: WebRouter, offline: list[Any], keys: dict[str, str]
) -> None:
    vendor.script("vendor-a", "search", Step.fail(503))
    vendor.script("vendor-b", "search", Step.ok(0.005))

    response = router.search("who won")

    assert (response.provider, response.request_id) == ("vendor-b", "att-0002")
    assert vendor.ledger.calls == (
        Call(1, "vendor-a", "search", "acct-a", "att-0001", "who won", "fail", 0.0),
        Call(2, "vendor-b", "search", "acct-b", "att-0002", "who won", "ok", 0.005),
    )
    assert vendor.ledger.charged() == 0.005
    assert vendor.pending() == {}
    assert offline == []
    _no_key_in(keys, vendor.ledger.calls, response.model_dump())


def test_lost_response_is_charged_though_the_caller_never_saw_it(
    vendor: FakeVendor, router: WebRouter, offline: list[Any], keys: dict[str, str]
) -> None:
    vendor.script("vendor-a", "search", Step.lost(0.004))
    vendor.script("vendor-b", "search", Step.ok(0.005))

    response = router.search("who won")

    assert response.provider == "vendor-b"
    assert vendor.ledger.rows() == [
        ("vendor-a", "search", "acct-a", "lost", 0.004),
        ("vendor-b", "search", "acct-b", "ok", 0.005),
    ]
    # The caller paid twice for one answer: the case a retry layer must account for, not repeat.
    assert vendor.ledger.charged() == 0.009
    assert vendor.ledger.charged("vendor-a") == 0.004
    assert vendor.pending() == {}
    assert offline == []
    _no_key_in(keys, vendor.ledger.calls, response.model_dump())
