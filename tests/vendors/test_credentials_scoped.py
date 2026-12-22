"""Vendor-wide headers and HTTP Basic follow the endpoint's own credential list, as injections do."""

from __future__ import annotations

import copy
from contextlib import closing
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from tests.vendors.conftest import Recorder
from tests.vendors.data import ACME, CREDENTIALS, _endpoint
from web_router.exceptions import ConfigurationError
from web_router.vendors.caller import VendorCaller
from web_router.vendors.catalog import VendorCatalog, builtin_catalog
from web_router.vendors.credentials import MappingCredentials, missing_credentials, summarize
from web_router.vendors.plan import plan_endpoint, plan_raw
from web_router.vendors.schema import Vendor
from web_router.vendors.values import applied, needed, resolve

_KEY_ONLY = _endpoint("acme.auth.validate", "GET", "/v1/validate", credentials=["api_key"])
_EVERY_KEY = _endpoint("acme.status.get", "GET", "/v1/status")


def _send(vendor: dict[str, Any], endpoint: str) -> httpx.Request:
    catalog = VendorCatalog([Vendor.model_validate(vendor)])
    recorder = Recorder()
    with closing(VendorCaller(CREDENTIALS, catalog=catalog, transport=httpx.MockTransport(recorder))) as caller:
        found = catalog.endpoint(endpoint)
        caller.send(plan_endpoint(catalog.vendor("acme"), found, {}))
    return recorder.last


def _acme(**changes: Any) -> dict[str, Any]:
    vendor = copy.deepcopy(ACME)
    vendor.update(changes)
    vendor["endpoints"] = [_KEY_ONLY, _EVERY_KEY]
    return vendor


def test_a_vendor_header_naming_an_excluded_credential_is_left_off() -> None:
    vendor = _acme(headers={"Acme-Version": "2026-01", "X-App-Echo": "{app_key}"})
    sent = _send(vendor, "acme.auth.validate")
    assert "x-app-echo" not in sent.headers
    assert sent.headers["acme-version"] == "2026-01"
    assert _send(vendor, "acme.status.get").headers["x-app-echo"] == "acme-app-secret"


def test_basic_auth_naming_an_excluded_credential_is_not_sent() -> None:
    vendor = _acme()
    vendor["auth"] = {**vendor["auth"], "basic": {"username": "{api_key}", "password": "{app_key}"}, "inject": []}
    assert "authorization" not in _send(vendor, "acme.auth.validate").headers
    assert _send(vendor, "acme.status.get").headers["authorization"].startswith("Basic ")


def _coingecko(host: str | None) -> httpx.Request:
    catalog = builtin_catalog()
    values = {"demo_api_key": "demo-key-123", "pro_api_key": "pro-key-456", **({"host": host} if host else {})}
    recorder = Recorder()
    caller = VendorCaller({"coingecko": values}, catalog=catalog, transport=httpx.MockTransport(recorder))
    with closing(caller):
        found = catalog.endpoint("coingecko.ping")
        caller.send(plan_endpoint(catalog.vendor("coingecko"), found, {}))
    return recorder.last


def test_each_coingecko_key_goes_only_to_its_own_host() -> None:
    demo = _coingecko(None)
    assert demo.url.host == "api.coingecko.com"
    assert demo.headers["x-cg-demo-api-key"] == "demo-key-123" and "x-cg-pro-api-key" not in demo.headers
    pro = _coingecko("pro-api.coingecko.com")
    assert pro.url.host == "pro-api.coingecko.com"
    assert pro.headers["x-cg-pro-api-key"] == "pro-key-456" and "x-cg-demo-api-key" not in pro.headers


@pytest.mark.parametrize(
    ("host", "matching", "other", "variable"),
    [
        ("api.gojinko.com", "api_key", "sandbox_api_key", "JINKO_API_KEY"),
        ("api.sandbox.gojinko.com", "sandbox_api_key", "api_key", "JINKO_SANDBOX_API_KEY"),
    ],
)
def test_jinko_requires_only_the_key_for_the_selected_host(host: str, matching: str, other: str, variable: str) -> None:
    catalog = builtin_catalog()
    vendor = catalog.vendor("jinko")
    endpoint = catalog.endpoint("jinko.demand.destinations")
    plan = plan_endpoint(vendor, endpoint, {"origin": "Country:US"})
    setting = {} if host == "api.gojinko.com" else {"host": host}
    recorder = Recorder()

    for values in (setting, {**setting, other: "alternate-key"}):
        credentials = MappingCredentials({"jinko": values})
        assert not summarize(vendor, credentials).configured
        assert missing_credentials(vendor, credentials, endpoint) == [variable]
        with (
            closing(VendorCaller(credentials, transport=httpx.MockTransport(recorder))) as caller,
            pytest.raises(ConfigurationError, match=variable),
        ):
            caller.send(plan)
    assert not recorder.requests

    credentials = MappingCredentials({"jinko": {**setting, matching: "matching-key"}})
    assert summarize(vendor, credentials).configured
    assert not missing_credentials(vendor, credentials, endpoint)
    with closing(VendorCaller(credentials, transport=httpx.MockTransport(recorder))) as caller:
        caller.send(plan)
    assert recorder.last.url.host == host
    assert recorder.last.headers["X-API-Key"] == "matching-key"


def test_a_when_must_name_a_setting_choice() -> None:
    vendor = _acme()
    vendor["auth"]["inject"][0]["when"] = {"region": "mars"}
    with pytest.raises(ValidationError, match="names no choice"):
        Vendor.model_validate(vendor)


@pytest.mark.parametrize(
    "condition",
    [{"region": "{unknown}"}, {"unknown": "{region}"}, {"region": "{api_key}"}],
)
def test_a_when_setting_reference_must_name_a_declared_setting(condition: dict[str, str]) -> None:
    vendor = _acme()
    vendor["auth"]["inject"][0]["when"] = condition
    with pytest.raises(ValidationError, match="names no choice"):
        Vendor.model_validate(vendor)


def test_a_brace_wrapped_when_value_is_a_reference_even_if_it_is_a_choice() -> None:
    vendor = _acme(settings={"region": {"env": ["ACME_REGION"], "choices": ["{unknown}"]}})
    vendor["auth"]["inject"][0]["when"] = {"region": "{unknown}"}
    with pytest.raises(ValidationError, match="names no choice"):
        Vendor.model_validate(vendor)


@pytest.mark.parametrize(
    ("issuer", "key", "missing", "sent"),
    [
        ("us", None, ["ACME_API_KEY"], None),
        ("us", "fake-api-key", [], "fake-api-key"),
        ("eu", "fake-api-key", [], None),
        (None, "fake-api-key", [], None),
    ],
)
def test_setting_references_agree_in_preflight_and_dispatch(
    issuer: str | None, key: str | None, missing: list[str], sent: str | None
) -> None:
    spec = _acme()
    spec["settings"]["issuer"] = {"env": ["ACME_ISSUER"]}
    spec["auth"]["credentials"]["api_key"]["required"] = False
    spec["auth"]["inject"][0]["when"] = {"region": "{issuer}"}
    vendor = Vendor.model_validate(spec)
    endpoint = vendor.endpoints[1]
    supplied = {"app_key": "fake-app-key"}
    if issuer is not None:
        supplied["issuer"] = issuer
    if key is not None:
        supplied["api_key"] = key
    credentials = MappingCredentials({"acme": supplied})
    assert missing_credentials(vendor, credentials, endpoint) == missing
    assert summarize(vendor, credentials).configured == (not missing)
    recorder = Recorder()
    plan = plan_endpoint(vendor, endpoint, {})
    catalog = VendorCatalog([vendor])
    with closing(VendorCaller(credentials, catalog=catalog, transport=httpx.MockTransport(recorder))) as caller:
        if missing:
            with pytest.raises(ConfigurationError, match="ACME_API_KEY"):
                caller.send(plan)
            assert not recorder.requests
        else:
            caller.send(plan)
            assert recorder.last.headers.get("X-Api-Key") == sent


@pytest.mark.parametrize(
    ("host", "path", "issuer", "key", "required"),
    [
        ("merchant", "/private/orders", "us", "fake-api-key", True),
        ("merchant", "/private/orders", "us", None, True),
        (None, "/private/orders", "us", "fake-api-key", False),
        ("merchant", "/public/orders", "us", "fake-api-key", False),
        ("merchant", "/public/orders", "us", None, False),
        ("merchant", "/private/orders", "eu", None, False),
        ("merchant", "/private/orders", "eu", "fake-api-key", False),
    ],
)
def test_raw_injection_requires_matching_host_path_and_setting(
    host: str | None, path: str, issuer: str, key: str | None, required: bool
) -> None:
    spec = _acme(hosts={"merchant": "https://merchant.acme.test/api"})
    spec["settings"]["issuer"] = {"env": ["ACME_ISSUER"]}
    spec["auth"]["credentials"]["api_key"]["required"] = False
    spec["auth"]["inject"][0].update(
        hosts=["merchant"], raw_path_prefixes=["/api/private"], when={"region": "{issuer}"}
    )
    vendor = Vendor.model_validate(spec)
    supplied = {"issuer": issuer, "app_key": "fake-app-key"}
    if key is not None:
        supplied["api_key"] = key
    credentials = MappingCredentials({"acme": supplied})
    recorder = Recorder()
    plan = plan_raw(vendor, "GET", path, query=None, body=None, headers=None, host=host)
    assert "api_key" not in needed(plan)
    with closing(VendorCaller(credentials, transport=httpx.MockTransport(recorder))) as caller:
        if required and key is None:
            with pytest.raises(ConfigurationError, match="ACME_API_KEY"):
                caller.send(plan)
            with pytest.raises(ConfigurationError, match="ACME_API_KEY"):
                resolve(plan, credentials)
            assert not recorder.requests
        else:
            caller.send(plan)
            assert recorder.last.headers.get("X-Api-Key") == (key if required else None)
            assert any(injection.name == "X-Api-Key" for injection in applied(plan, resolve(plan, credentials))) == (
                required and key is not None
            )
