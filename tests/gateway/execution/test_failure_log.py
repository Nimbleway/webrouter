"""A call whose backends failed tells the operator which failed and how, and nothing a backend sent."""

from __future__ import annotations

import dataclasses
import logging
from collections.abc import Iterator

import httpx
import pytest
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider import vendor as fake_vendor
from tests.gateway.execution.conftest import KEYS, SET, TEAM, WIDE, Rig, config, new_id
from tests.gateway.isolation.accounts import CHAIN

from web_router.exceptions import DeadlineExceededError
from web_router.routing import AttemptResult, PriceSnapshot
from web_router_gateway.execution import Call, ExecutionCode, ExecutionError, dispatch
from web_router_gateway.execution.dispatch import log_failures
from web_router_gateway.execution.settlement import Settled

METHODS = ("search", "extract", "answer")
MARKER_TEXT = "marker-vendor-text-9f3c"
CALLS = {
    "search": Call("search", {"query": "q"}, "auto"),
    "extract": Call("extract", {"urls": ["https://example.com/a"]}, "auto"),
    "answer": Call("answer", {"query": "q"}, "auto"),
}


def prices() -> PriceSnapshot:
    overrides = {(method, name, None): 0.001 * (i + 1) for method in METHODS for i, name in enumerate(CHAIN)}
    return PriceSnapshot(version="failure-log", overrides=overrides)  # vendor-a is cheaper, so it goes first


@pytest.fixture
def vendor() -> Iterator[FakeVendor]:
    fake = FakeVendor({key: SET for key in KEYS.values()})
    with fake.installed(*CHAIN, methods=METHODS):
        yield fake


@pytest.fixture
def leaky(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every failure carry the backend's key in its URL and header, and the backend's own text."""

    def failure(provider: str, method: str, step: Step) -> httpx.HTTPError:
        key = KEYS[provider]
        request = httpx.Request("POST", f"https://{provider}.test/{method}?key={key}", headers={"x-api-key": key})
        body = {"error": f"{MARKER_TEXT}: key {key} refused"}
        response = httpx.Response(step.status, request=request, json=body)
        return httpx.HTTPStatusError(f"{MARKER_TEXT} {key}", request=request, response=response)

    monkeypatch.setattr(fake_vendor, "_failure", failure)


def assert_nothing_leaked(caplog: pytest.LogCaptureFixture) -> None:
    for secret in (MARKER_TEXT, *KEYS.values()):
        assert secret not in caplog.text  # the handler's text holds each record's traceback too


@pytest.mark.usefixtures("leaky")
@pytest.mark.parametrize("method", METHODS)
async def test_a_call_no_backend_answered_warns_with_each_attempt_and_leaks_nothing(
    rig: Rig, vendor: FakeVendor, caplog: pytest.LogCaptureFixture, method: str
) -> None:
    vendor.script("vendor-a", method, Step.fail(401)).script("vendor-b", method, Step.fail(503))
    caplog.set_level(logging.DEBUG)
    request_id = new_id()
    with pytest.raises(ExecutionError) as caught:
        await rig.executor(prices=prices).run(WIDE, CALLS[method], request_id=request_id)
    assert (caught.value.status, caught.value.code) == (502, ExecutionCode.PROVIDER_ERROR)
    assert caught.value.message == "every provider this key may use failed"
    [warning] = [r for r in caplog.records if r.levelno == logging.WARNING and request_id in r.getMessage()]
    assert warning.getMessage() == (
        f"request {request_id}: no backend answered this {method} call: vendor-a=401, vendor-b=503"
    )
    assert_nothing_leaked(caplog)


async def test_failed_attempts_a_fallback_made_up_for_are_info(
    rig: Rig, vendor: FakeVendor, caplog: pytest.LogCaptureFixture
) -> None:
    vendor.script("vendor-a", "search", Step.fail(401)).script("vendor-b", "search", Step.ok(0.002))
    caplog.set_level(logging.DEBUG)
    request_id = new_id()
    served = await rig.executor(prices=prices).run(WIDE, CALLS["search"], request_id=request_id)
    assert served.response.provider == "vendor-b"
    [info] = [r for r in caplog.records if request_id in r.getMessage()]
    assert (info.levelno, info.getMessage()) == (
        logging.INFO,
        f"request {request_id}: vendor-b answered this search call after vendor-a=401",
    )
    vendor.script("vendor-a", "search", Step.ok(0.001))
    first_try = new_id()
    await rig.executor(prices=prices).run(WIDE, CALLS["search"], request_id=first_try)
    assert not [r for r in caplog.records if first_try in r.getMessage()]  # nothing failed, so nothing to say


async def test_a_chain_a_budget_hold_stopped_says_so(
    rig: Rig, vendor: FakeVendor, caplog: pytest.LogCaptureFixture
) -> None:
    vendor.script("vendor-a", "search", Step.fail(503))
    gateway = config(teams=[{"id": TEAM, "budgets": [{"limit_usd": 0.0015, "period": "day"}]}])
    request_id = new_id()
    with pytest.raises(ExecutionError) as caught:
        await rig.executor(gateway, prices=prices).run(WIDE, CALLS["search"], request_id=request_id)
    assert caught.value.status == 402
    assert (
        f"request {request_id}: no backend answered this search call: vendor-a=503; "
        f"stopped by {caught.value.code.value}"
    ) in caplog.text


async def test_backends_out_of_time_are_named_by_the_limit_that_stopped_them(
    rig: Rig, vendor: FakeVendor, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A backend stopped with call time left was cut off for the next one; the last one ran into the call's deadline."""
    monkeypatch.setattr(fake_vendor, "_failure", lambda provider, *_: DeadlineExceededError(provider, 1.0))
    vendor.script("vendor-a", "search", Step.fail()).script("vendor-b", "search", Step.fail())
    request_id = new_id()
    with pytest.raises(ExecutionError):
        await rig.executor(prices=prices).run(WIDE, CALLS["search"], request_id=request_id)
    assert (
        f"request {request_id}: no backend answered this search call: "
        "vendor-a=HopTimeoutError, vendor-b=DeadlineExceededError"
    ) in caplog.messages


def test_a_label_that_is_not_a_status_or_a_class_name_is_logged_as_unknown(
    caplog: pytest.LogCaptureFixture,
) -> None:
    result = AttemptResult(
        id="search:vendor-a",
        tool="search",
        provider="vendor-a",
        mode=None,
        charged_usd=0.0,
        est_cost_usd=None,
        seconds=0.1,
        error=f"{MARKER_TEXT} x",
    )
    token = dataclasses.replace(result, error="x9Kq2Lm7Rv4Tz8Wb1Nc6Hd3Jf5Gs0Pa2Ye7Ui4Ow")
    log_failures("rid", Settled("search", None, (result, token), 0, 0))
    log_failures("none-sent", Settled("search", None, (), 0, 0))
    assert caplog.messages == [
        "request rid: no backend answered this search call: vendor-a=unknown, vendor-a=unknown",
        "request none-sent: no backend answered this search call: none",
    ]


async def test_the_reason_is_logged_even_when_the_store_cannot_settle_the_call(
    rig: Rig, vendor: FakeVendor, caplog: pytest.LogCaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    def down(*_: object) -> None:
        raise ExecutionError(ExecutionCode.BUDGET_STORE_UNAVAILABLE)

    monkeypatch.setattr(dispatch, "settle_call", down)
    vendor.script("vendor-a", "search", Step.fail(401)).script("vendor-b", "search", Step.fail(503))
    request_id = new_id()
    with pytest.raises(ExecutionError):
        await rig.executor(prices=prices).run(WIDE, CALLS["search"], request_id=request_id)
    assert f"request {request_id}: no backend answered this search call: vendor-a=401, vendor-b=503" in caplog.text
