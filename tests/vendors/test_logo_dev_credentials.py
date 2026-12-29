"""Logo.dev's CDN and JSON API each receive only their own key."""

from contextlib import closing

import httpx
import pytest
from pydantic import ValidationError

from tests.vendors.conftest import Recorder
from web_router import WebRouter
from web_router.exceptions import ConfigurationError
from web_router.vendors.caller import VendorCaller
from web_router.vendors.catalog import builtin_catalog
from web_router.vendors.credentials import MappingCredentials
from web_router.vendors.plan import plan_endpoint, plan_raw
from web_router.vendors.schema import Vendor

_KEYS = {"publishable_key": "test-public-key", "secret_key": "test-rest-key"}


@pytest.mark.parametrize("named", [False, True])
def test_logo_dev_sends_only_the_key_for_each_host(named: bool, recorder: Recorder) -> None:
    catalog = builtin_catalog()
    vendor = catalog.vendor("logo-dev")
    if named:
        image = plan_endpoint(vendor, catalog.endpoint("logo-dev.logo.by_domain"), {"domain": "example.com"})
        rest = plan_endpoint(vendor, catalog.endpoint("logo-dev.brands.search"), {"q": "Example"})
    else:
        image = plan_raw(vendor, "GET", "/example.com", host="img", query=None, body=None, headers=None)
        rest = plan_raw(vendor, "GET", "/v2/search", query={"q": "Example"}, body=None, headers=None)

    credentials = MappingCredentials({"logo-dev": _KEYS})
    with closing(VendorCaller(credentials, transport=httpx.MockTransport(recorder))) as caller:
        caller.send(image)
        caller.send(rest)

    image_request, rest_request = recorder.requests
    assert image_request.url.host == "img.logo.dev"
    assert image_request.url.params["token"] == _KEYS["publishable_key"]
    assert "Authorization" not in image_request.headers
    assert rest_request.url.host == "api.logo.dev"
    assert rest_request.headers["Authorization"] == f"Bearer {_KEYS['secret_key']}"
    assert "token" not in rest_request.url.params


@pytest.mark.parametrize(
    ("host", "key", "other_key", "variable"),
    [
        (None, "secret_key", "publishable_key", "LOGO_DEV_SECRET_KEY"),
        ("img", "publishable_key", "secret_key", "LOGO_DEV_PUBLISHABLE_KEY"),
    ],
)
def test_logo_dev_raw_requires_only_the_selected_hosts_key(
    host: str | None, key: str, other_key: str, variable: str, recorder: Recorder
) -> None:
    vendor = builtin_catalog().vendor("logo-dev")
    plan = plan_raw(vendor, "GET", "/example", host=host, query=None, body=None, headers=None)
    transport = httpx.MockTransport(recorder)
    wrong = MappingCredentials({"logo-dev": {other_key: _KEYS[other_key]}})
    with closing(VendorCaller(wrong, transport=transport)) as caller, pytest.raises(ConfigurationError, match=variable):
        caller.send(plan)
    assert not recorder.requests

    matching = MappingCredentials({"logo-dev": {key: _KEYS[key]}})
    with closing(VendorCaller(matching, transport=transport)) as caller:
        caller.send(plan)
    assert len(recorder.requests) == 1


@pytest.mark.parametrize(
    "keys", [{}, {"secret_key": _KEYS["secret_key"]}, {"publishable_key": _KEYS["publishable_key"]}, _KEYS]
)
def test_logo_dev_configured_listing_accounts_for_both_hosts(keys: dict[str, str]) -> None:
    credentials = MappingCredentials({"logo-dev": keys})
    with WebRouter(data_api_credentials=credentials) as router:
        configured = {vendor.vendor for vendor in router.data_apis(configured=True)}
    assert ("logo-dev" in configured) == (keys == _KEYS)


def test_scoped_injection_refuses_an_unknown_host() -> None:
    definition = builtin_catalog().vendor("logo-dev").model_dump(by_alias=True)
    definition["auth"]["inject"][0]["hosts"] = ["unlisted"]
    with pytest.raises(ValidationError, match="unknown host 'unlisted'"):
        Vendor.model_validate(definition)
