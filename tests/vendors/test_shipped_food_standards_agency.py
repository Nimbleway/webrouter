"""The shipped Food Standards Agency catalog exposes Welsh through a named call."""

import httpx

from tests.vendors.conftest import Recorder
from web_router import WebRouter
from web_router.vendors.caller import VendorCaller

SEARCH = "food-standards-agency.establishments.search"


def test_named_calls_can_request_welsh() -> None:
    recorder = Recorder()
    with WebRouter() as router:
        router._vendor_caller = VendorCaller({}, transport=httpx.MockTransport(recorder))
        router.call_data_api(SEARCH, {"language": "cy-GB", "name": "Cafe"})
        router.call_data_api(SEARCH)

    welsh, default = recorder.requests
    assert welsh.headers["Accept-Language"] == "cy-GB"
    assert welsh.headers["x-api-version"] == "2"
    assert welsh.headers["Accept"] == "application/json"
    assert dict(welsh.url.params) == {"name": "Cafe"}
    assert "Accept-Language" not in default.headers
