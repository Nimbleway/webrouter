"""An endpoint's own ``timeout`` for a slow vendor call, and body inputs ``nest``-ed inside one object."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from tests.vendors.conftest import Recorder
from tests.vendors.data import KEYLESS
from web_router.constants_vendors import VENDOR_ENDPOINT_TIMEOUT_MAX, VENDOR_HTTP_TIMEOUT
from web_router.exceptions import MissingParameterError, UnsupportedParameterError
from web_router.vendors.caller import VendorCaller
from web_router.vendors.catalog import VendorCatalog
from web_router.vendors.plan import plan_endpoint
from web_router.vendors.schema import Vendor

_DOCS = {"docs_url": "https://docs.example.com/x", "verified": {"docs": "https://docs.example.com/x"}}


def _vendor(*endpoints: dict[str, Any]) -> Vendor:
    return Vendor.model_validate({**KEYLESS, "endpoints": [{"kind": "read", **_DOCS, **e} for e in endpoints]})


_SLOW = {"id": "openco.slow", "name": "slow", "method": "GET", "path": "/slow", "timeout": 150}
_FAST = {"id": "openco.fast", "name": "fast", "method": "GET", "path": "/fast"}
_MESH = {
    "id": "openco.mesh",
    "name": "mesh",
    "method": "POST",
    "path": "/mesh",
    "params": {
        "agent_id": {"in": "body", "required": True, "enum": ["Agent"]},
        "tool": {"in": "body", "nest": "input", "required": True, "enum": ["get_info"]},
        "raw_data_only": {"in": "body", "type": "boolean", "nest": "input", "required": True, "enum": [True]},
        "tool_arguments": {"in": "body", "type": "object", "nest": "input", "required": True},
    },
}


def _send(vendor: Vendor, endpoint: str, params: dict[str, Any], *, timeout: float = VENDOR_HTTP_TIMEOUT) -> Recorder:
    catalog = VendorCatalog([vendor])
    recorder = Recorder()
    caller = VendorCaller({}, catalog=catalog, timeout=timeout, transport=httpx.MockTransport(recorder))
    try:
        caller.send(plan_endpoint(vendor, catalog.endpoint(endpoint), params))
    finally:
        caller.close()
    return recorder


def test_an_endpoint_timeout_longer_than_the_routers_is_used_for_that_call() -> None:
    recorder = _send(_vendor(_SLOW, _FAST), "openco.slow", {})
    assert recorder.last.extensions["timeout"]["read"] == 150


def test_other_calls_keep_the_routers_timeout() -> None:
    recorder = _send(_vendor(_SLOW, _FAST), "openco.fast", {})
    assert recorder.last.extensions["timeout"]["read"] == VENDOR_HTTP_TIMEOUT


def test_a_router_built_with_a_longer_timeout_keeps_its_own() -> None:
    recorder = _send(_vendor(_SLOW), "openco.slow", {}, timeout=200)
    assert recorder.last.extensions["timeout"]["read"] == 200


@pytest.mark.parametrize("timeout", [VENDOR_ENDPOINT_TIMEOUT_MAX + 1, float("nan"), float("inf")])
def test_an_endpoint_timeout_past_the_cap_or_not_a_number_is_refused(timeout: float) -> None:
    with pytest.raises(ValidationError):
        _vendor({**_SLOW, "timeout": timeout})


def test_nested_inputs_go_inside_their_object() -> None:
    vendor = _vendor(_MESH)
    params = {"agent_id": "Agent", "tool": "get_info", "raw_data_only": True, "tool_arguments": {"id": "eth"}}
    assert _send(vendor, "openco.mesh", params).body() == {
        "agent_id": "Agent",
        "input": {"tool": "get_info", "raw_data_only": True, "tool_arguments": {"id": "eth"}},
    }


def test_a_nested_constant_is_still_enforced() -> None:
    vendor = _vendor(_MESH)
    params = {"agent_id": "Agent", "tool": "other_tool", "raw_data_only": True, "tool_arguments": {}}
    with pytest.raises(UnsupportedParameterError, match="tool='get_info'"):
        plan_endpoint(vendor, vendor.endpoints[0], params)


def test_a_nested_required_input_cannot_be_left_out() -> None:
    vendor = _vendor(_MESH)
    with pytest.raises(MissingParameterError):
        plan_endpoint(vendor, vendor.endpoints[0], {"agent_id": "Agent", "tool": "get_info", "tool_arguments": {}})


def test_nest_belongs_to_body_inputs_only() -> None:
    bad = {**_FAST, "params": {"q": {"in": "query", "nest": "input"}}}
    with pytest.raises(ValidationError, match="not a body input"):
        _vendor(bad)


def test_a_body_input_named_like_a_nest_is_refused() -> None:
    bad = {**_MESH, "params": {**_MESH["params"], "input": {"in": "body", "type": "object"}}}
    with pytest.raises(ValidationError, match="clashes"):
        _vendor(bad)


def test_nest_belongs_to_json_bodies_only() -> None:
    bad = {**_MESH, "body_type": "form"}
    with pytest.raises(ValidationError, match="not JSON"):
        _vendor(bad)
