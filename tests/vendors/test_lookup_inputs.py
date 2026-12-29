"""Alternative selectors and timeouts on the shipped company lookups."""

from __future__ import annotations

from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from tests.vendors.conftest import Recorder
from tests.vendors.data import _endpoint
from web_router import WebRouter
from web_router.constants_vendors import VENDOR_ENDPOINT_TIMEOUT_MAX
from web_router.exceptions import MissingParameterError
from web_router.vendors.caller import VendorCaller
from web_router.vendors.schema import VendorEndpoint

_COMPANY = {
    "id": "f000000000001",
    "ln_url": "https://www.linkedin.com/company/example",
    "ln_slug": "example",
    "fqdn": "example.com",
    "website": "https://example.com",
    "abn": "47065475149",
}
_PERSON = {
    "id": "fp000000000001",
    "ln_url": "https://www.linkedin.com/in/example",
    "ln_slug": "example",
    "work_email": "work@example.com",
    "personal_email": "person@example.com",
}
_ICIJ = {"query": "Example Trading Ltd", "queries": {"q0": {"query": "Example Trading Ltd"}}}


@pytest.mark.parametrize(
    ("name", "modifiers", "selectors"),
    [
        ("firmable.companies.get", {"country": "AU"}, _COMPANY),
        ("firmable.people.get", {}, _PERSON),
        ("firmable.tech.get", {"withEvidence": True}, _COMPANY),
        ("icij-offshore-leaks.reconcile.match", {"type": "Entity"}, _ICIJ),
        ("icij-offshore-leaks.reconcile.match_in_leak", {"dataset": "panama-papers"}, _ICIJ),
    ],
)
def test_lookup_requires_a_selector_and_preserves_each_form(
    name: str, modifiers: dict[str, Any], selectors: dict[str, Any], recorder: Recorder
) -> None:
    credentials = {"firmable": {"api_key": "test-firmable"}}
    with WebRouter(data_api_credentials=credentials) as router:
        router._vendor_caller = VendorCaller(credentials, transport=httpx.MockTransport(recorder))
        with pytest.raises(MissingParameterError, match="requires at least one") as exc:
            router.call_data_api(name, modifiers)
        assert exc.value.parameters == sorted(selectors)
        empty = {key: {} if isinstance(value, dict) else "" for key, value in selectors.items()}
        with pytest.raises(MissingParameterError, match="requires at least one"):
            router.call_data_api(name, {**modifiers, **empty})
        assert not recorder.requests

        for supplied in [*({key: value} for key, value in selectors.items()), selectors]:
            router.call_data_api(name, {**modifiers, **supplied})
            if name.startswith("firmable."):
                expected_query = {
                    key: str(value).lower() if isinstance(value, bool) else value for key, value in modifiers.items()
                }
                assert dict(recorder.last.url.params) == {**expected_query, **supplied}
            else:
                assert recorder.body() == {**{k: v for k, v in modifiers.items() if k != "dataset"}, **supplied}


@pytest.mark.parametrize("names", [["id", "unknown"], ["id", "id"]])
def test_required_any_names_distinct_declared_inputs(names: list[str]) -> None:
    endpoint = _endpoint("acme.lookup", "GET", "/lookup", params={"id": {"in": "query"}}, required_any=names)
    with pytest.raises(ValidationError, match="required_any must name distinct declared inputs"):
        VendorEndpoint.model_validate(endpoint)


@pytest.mark.parametrize(
    ("endpoint", "params", "seconds"),
    [
        ("cbinsights.organizations.scouting_report", {"orgId": "123"}, VENDOR_ENDPOINT_TIMEOUT_MAX),
        ("vainu.organizations.query", {"database": "FI", "query": {"?EQ": {"business_id": "FI25578642"}}}, 120),
    ],
)
def test_slow_company_calls_apply_the_shipped_timeout(endpoint: str, params: dict[str, Any], seconds: float) -> None:
    credentials = {
        "cbinsights": {"token": "mock-cbi"},
        "vainu": {"client_id": "mock-id", "client_secret": "mock-secret"},
    }

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/oauth/token/":
            return httpx.Response(200, json={"access_token": "mock-token", "expires_in": 3600})
        return httpx.Response(200, json={"ok": True})

    recorder = Recorder(respond)
    with WebRouter(data_api_credentials=credentials) as router:
        router._vendor_caller = VendorCaller(credentials, transport=httpx.MockTransport(recorder))
        router.call_data_api(endpoint, params)
    assert recorder.last.extensions["timeout"]["read"] == seconds
