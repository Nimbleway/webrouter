"""The ``timeouts`` section of gateway.yaml."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from web_router_gateway.config import GatewayConfig


def _timeouts(given: dict[str, Any] | None = None) -> dict[str, Any]:
    return GatewayConfig.model_validate({} if given is None else {"timeouts": given}).timeouts.model_dump()


def test_the_defaults() -> None:
    assert _timeouts() == {
        "vendor_seconds": {"search": 15, "answer": 15, "extract": 90},
        "call_seconds": 300,
        "ingress_seconds": None,
    }


def test_a_method_left_out_keeps_its_default() -> None:
    assert _timeouts({"vendor_seconds": {"search": 5}})["vendor_seconds"] == {"search": 5, "answer": 15, "extract": 90}


@pytest.mark.parametrize(
    ("field", "value"),
    [*(("vendor", value) for value in (0, -1, 601, True, float("nan"), float("inf"))), ("call", 0), ("call", 601)],
)
def test_what_is_not_above_0_and_up_to_600_seconds_is_refused(field: str, value: float) -> None:
    given = {"call_seconds": value} if field == "call" else {"vendor_seconds": {"search": value}, "call_seconds": 600}
    with pytest.raises(ValidationError, match=r"timeouts\.(call_seconds|vendor_seconds\.search)"):
        _timeouts(given)


def test_a_method_with_no_vendor_limit_is_refused() -> None:
    with pytest.raises(ValidationError, match="live_data"):
        _timeouts({"vendor_seconds": {"live_data": 10}})


def test_a_vendor_limit_that_leaves_no_time_for_a_fallback_is_refused() -> None:
    with pytest.raises(ValidationError, match=r"vendor_seconds\.extract \(90\) must be below call_seconds"):
        _timeouts({"call_seconds": 90})


def test_a_path_that_closes_before_a_call_can_answer_is_refused() -> None:
    with pytest.raises(ValidationError, match=r"ingress_seconds \(304\) must be at least .* \(305\)"):
        _timeouts({"ingress_seconds": 304})
    assert _timeouts({"ingress_seconds": 305})["ingress_seconds"] == 305


def test_the_path_must_also_cover_a_wait_for_a_concurrency_slot() -> None:
    given = {"timeouts": {"ingress_seconds": 310}, "limits": {"wait_seconds": 10}}
    with pytest.raises(ValidationError, match=r"\(315\)"):
        GatewayConfig.model_validate(given)


@pytest.mark.parametrize("value", [0, -1, 86401, True, float("nan")])
def test_an_ingress_limit_not_above_0_and_up_to_a_day_is_refused(value: float) -> None:
    with pytest.raises(ValidationError, match=r"timeouts\.ingress_seconds"):
        _timeouts({"ingress_seconds": value})
