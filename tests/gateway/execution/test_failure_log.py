"""A call whose backends failed tells the operator which failed and how, and nothing a backend sent."""

from __future__ import annotations

import contextlib
import dataclasses
import logging
from collections.abc import Iterator

import httpx
import pytest
from tests.fixtures.fake_provider import FakeVendor, Step
from tests.fixtures.fake_provider import vendor as fake_vendor
from tests.gateway.execution.conftest import KEYS, SET, TEAM, WIDE, Rig, config, new_id
from tests.gateway.isolation.accounts import CHAIN

from web_router.routing import AttemptResult, PriceSnapshot
from web_router_gateway.execution import Call, ExecutionCode, ExecutionError, Grant, dispatch
from web_router_gateway.execution.dispatch import log_failures
from web_router_gateway.execution.settlement import Settled
from web_router_gateway.providers import gateway_pool

METHODS = ("search", "extract")
MARKER_TEXT = "marker-vendor-text-9f3c"
SHORT_KEY = "k7Qz"  # a short key, so no length rule can be what keeps it out
CALLS = {
    "search": Call("search", {"query": "q"}, "auto"),
    "extract": Call("extract", {"urls": ["https://example.com/a"]}, "auto"),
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
    """Make every failure carry a long and a short key in its URL and header, and the backend's own text."""

    def failure(provider: str, method: str, step: Step) -> httpx.HTTPError:
        key = f"{KEYS[provider]}-{SHORT_KEY}"
        request = httpx.Request("POST", f"https://{provider}.test/{method}?key={key}", headers={"x-api-key": key})
        body = {"error": f"{MARKER_TEXT}: key {key} refused"}
        response = httpx.Response(step.status, request=request, json=body)
        return httpx.HTTPStatusError(f"{MARKER_TEXT} {key}", request=request, response=response)

    monkeypatch.setattr(fake_vendor, "_failure", failure)


def assert_nothing_leaked(caplog: pytest.LogCaptureFixture) -> None:
    for secret in (MARKER_TEXT, SHORT_KEY, *KEYS.values()):
        assert secret not in caplog.text  # the handler's text holds each record's traceback too


@pytest.mark.usefixtures("leaky")
async def test_a_call_no_backend_answered_warns_with_each_attempt_and_leaks_nothing(
    rig: Rig, vendor: FakeVendor, caplog: pytest.LogCaptureFixture
) -> None:
    method = "extract"  # the other tests search, so a method named in the line by mistake fails one of them
    vendor.script("vendor-a", method, Step.fail(401)).script("vendor-b", method, Step.fail(503))
    caplog.set_level(logging.DEBUG)
    request_id = new_id()
    with pytest.raises(ExecutionError) as caught:
        await rig.executor(prices=prices).run(WIDE, CALLS[method], request_id=request_id)
    assert (caught.value.status, caught.value.code) == (502, ExecutionCode.PROVIDER_ERROR)
    assert caught.value.message == "every provider this key may use failed"
    [warning] = [r for r in caplog.records if r.levelno == logging.WARNING and request_id in r.getMessage()]
    assert warning.getMessage() == (
        f"request {request_id}, credential set {SET}: "
        f"no backend answered this {method} call: vendor-a=401, vendor-b=503"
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
        f"request {request_id}, credential set {SET}: vendor-b answered this search call after vendor-a=401",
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
        f"request {request_id}, credential set {SET}: no backend answered this search call: vendor-a=503; "
        f"stopped by {caught.value.code.value}"
    ) in caplog.text


async def test_a_failed_call_names_the_credential_set_it_ran_on(
    rig: Rig, vendor: FakeVendor, caplog: pytest.LogCaptureFixture
) -> None:
    sets = ("main", "spare")
    gateway = config(
        credentials=[{"id": one, "vendor": "vendor-a", "values": {"api_key": f"env:{one.upper()}"}} for one in sets],
        credential_sets=[{"id": one, "members": [one]} for one in sets],
    )
    environ = {"MAIN": KEYS["vendor-a"]}
    call = Call("search", {"query": "q"}, "vendor-a")

    async def warned(credential_set: str) -> list[str]:
        caplog.clear()
        request_id = new_id()
        with contextlib.suppress(ExecutionError):
            drawn = iter([Grant(credential_set)])  # a second draw could name another set
            executor = rig.executor(gateway, prices=prices, grants=lambda _: next(drawn))
            await executor.run(WIDE, call, request_id=request_id)
        warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
        return [line.replace(request_id, "rid") for line in warnings]

    rig.pool = gateway_pool(gateway, environ)
    try:
        assert await warned("main") == []
        assert await warned("spare") == ["credential set spare cannot be used: check its credentials and secrets"]
        environ["SPARE"] = SHORT_KEY
        vendor.script("vendor-a", "search", Step.fail(401))
        assert await warned("spare") == [
            "request rid, credential set spare: no backend answered this search call: vendor-a=401"
        ]
    finally:
        rig.pool.close()


def test_a_status_class_name_or_code_is_logged_as_it_is_and_anything_else_as_unknown(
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
        error="x9Kq2Lm7Rv4Tz8Wb1Nc6Hd3Jf5Gs0Pa2Ye7Ui4Ow",  # a token's shape
    )
    named = [dataclasses.replace(result, error=label) for label in ("HopTimeoutError", "cooling_down")]
    log_failures("rid", "main", Settled("search", None, (result, *named), 0, 0))
    log_failures("none-sent", "main", Settled("search", None, (), 0, 0))
    assert caplog.messages == [
        "request rid, credential set main: no backend answered this search call: "
        "vendor-a=unknown, vendor-a=HopTimeoutError, vendor-a=cooling_down",
        "request none-sent, credential set main: no backend answered this search call: none",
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
    assert (
        f"request {request_id}, credential set {SET}: no backend answered this search call: vendor-a=401, vendor-b=503"
        in caplog.text
    )
