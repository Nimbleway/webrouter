"""The library calling a real ``up`` process over the fake vendor, beside direct calls in the caller's own process."""

from __future__ import annotations

import time

import pytest

from tests.fixtures.fake_provider import FakeVendor
from tests.gateway.server.conftest import Up, _reservation_states
from tests.gateway.server.fake_up import SLOW, SLOW_SECONDS
from web_router import AsyncWebRouter, DeadlineExceededError, GatewayError, WebRouter
from web_router.exceptions import ConfigurationError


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


def test_a_call_whose_answer_was_lost_is_repeated_without_a_second_charge(serving: Up) -> None:
    """The Gateway finishes a call whose caller gave up, so under the same key no repeat of it is run."""
    url = f"http://127.0.0.1:{serving.env['WEB_ROUTER_GATEWAY_PORT']}"
    refusals: list[GatewayError] = []
    with WebRouter("vendor-a", gateway_url=url, api_key=serving.token) as remote:
        with pytest.raises(DeadlineExceededError):
            remote.search(SLOW, timeout=SLOW_SECONDS / 4, idempotency_key="once")
        deadline = time.monotonic() + SLOW_SECONDS * 5
        while not refusals or refusals[-1].code == "request_in_progress":
            assert time.monotonic() < deadline, "the first call never finished"
            with pytest.raises(GatewayError) as refused:
                remote.search(SLOW, idempotency_key="once")
            refusals.append(refused.value)
            time.sleep(0.1)
        assert remote.search("another", idempotency_key="twice").results
    assert (refusals[0].code, refusals[0].retryable) == ("request_in_progress", True)
    assert (refusals[-1].code, refusals[-1].retryable) == ("already_completed", False)
    assert len({refusal.details["original_request_id"] for refusal in refusals}) == 1
    serving.process.kill()
    serving.process.communicate()
    assert _reservation_states(serving.env).count("settled") == 2, "one charge for each key"


def test_auto_with_a_level_is_refused_before_it_is_sent_and_plain_auto_is_served(serving: Up) -> None:
    """The library and the Gateway agree: ``auto`` runs on the team's routing profile, so it takes no level."""
    url = f"http://127.0.0.1:{serving.env['WEB_ROUTER_GATEWAY_PORT']}"
    with (
        WebRouter("auto:fast", gateway_url=url, api_key=serving.token) as leveled,
        WebRouter("auto", gateway_url=url, api_key=serving.token) as plain,
    ):
        with pytest.raises(ConfigurationError, match="'auto'"):
            leveled.search("q")
        with pytest.raises(ConfigurationError, match="'auto'"):
            plain.search("q", vendor="search:auto:fast")
        assert plain.search("q").results
    serving.process.kill()
    serving.process.communicate()
    assert _reservation_states(serving.env) == ["settled"], "only plain auto reached the Gateway"
