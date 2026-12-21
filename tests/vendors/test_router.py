"""The vendor methods on WebRouter and AsyncWebRouter, against the shipped catalog."""

from __future__ import annotations

import httpx
import pytest

from tests.vendors.conftest import Recorder
from web_router import AsyncWebRouter, WebRouter
from web_router.exceptions import ConfigurationError, MissingParameterError
from web_router.exceptions_vendors import VendorNotFoundError, VendorWriteRefusedError
from web_router.vendors.caller import VendorCaller

DATADOG = {"datadog": {"api_key": "dd-api", "app_key": "dd-app"}}


def _wire(router: WebRouter | AsyncWebRouter, recorder: Recorder) -> None:
    router._vendor_caller = VendorCaller(
        router.vendor_credential_source(),
        transport=httpx.MockTransport(recorder),
        async_transport=httpx.MockTransport(recorder),
    )


def test_vendors_lists_the_catalog_with_what_is_missing() -> None:
    with WebRouter(data_api_credentials=DATADOG) as router:
        rows = {row.vendor: row for row in router.data_apis()}
        assert rows["datadog"].configured
        assert not rows["google-ads"].configured
        assert "GOOGLE_ADS_DEVELOPER_TOKEN" in rows["google-ads"].missing
        configured = {row.vendor for row in router.data_apis(configured=True)}
        assert "datadog" in configured
        assert "google-ads" not in configured
        # The rest of the configured list is vendors that need no key at all.
        keyless = {row.vendor for row in router.data_apis() if not router.data_api(row.vendor).auth.credentials}
        keyless |= {
            row.vendor
            for row in router.data_apis()
            if all(not spec.required for spec in router.data_api(row.vendor).auth.credentials.values())
        }
        assert configured - {"datadog"} <= keyless
        assert all(row.category == "advertising" for row in router.data_apis(category="advertising"))


def test_describe_and_find() -> None:
    with WebRouter() as router:
        assert router.data_api("google-ads").name == "Google Ads"
        assert router.data_api_endpoint("datadog.logs.search").method == "POST"
        found = [endpoint.id for endpoint in router.find_data_api_endpoints("datadog error logs")]
        assert found[0] == "datadog.logs.search"
        reads = router.find_data_api_endpoints("google ads campaigns", kind="read")
        assert all(endpoint.kind == "read" for endpoint in reads)
        with pytest.raises(VendorNotFoundError):
            router.data_api_endpoint("datadog.nope")


def test_call_vendor_sends_to_the_vendor() -> None:
    recorder = Recorder()
    credentials = {**DATADOG, "datadog": {**DATADOG["datadog"], "site": "datadoghq.eu"}}
    with WebRouter(data_api_credentials=credentials) as router:
        _wire(router, recorder)
        response = router.call_data_api("datadog.monitors.search", {"query": "status:alert", "per_page": 5})

    assert response.data == {"ok": True}
    assert str(recorder.last.url) == "https://api.datadoghq.eu/api/v1/monitor/search?query=status%3Aalert&per_page=5"
    assert recorder.last.headers["DD-API-KEY"] == "dd-api"
    assert recorder.last.headers["DD-APPLICATION-KEY"] == "dd-app"


@pytest.mark.parametrize("job", ["advanced_search_ids", "advanced_search"])
@pytest.mark.parametrize("sort", ["id", "employee_count,name", "relevance,revenue,founded_year"])
def test_leadfeeder_advanced_search_sends_one_sort_value(job: str, sort: str) -> None:
    recorder = Recorder()
    endpoint = f"leadfeeder.companies.{job}_jobs.create"
    params = {"account_id": "123456", "data": {"type": f"companies_{job}_job"}, "sort_field": sort}
    with WebRouter(data_api_credentials={"leadfeeder": {"api_key": "leadfeeder-test"}}) as router:
        assert router.data_api_endpoint(endpoint).params["sort_field"].type == "string"
        _wire(router, recorder)
        router.call_data_api(endpoint, params)

    assert recorder.last.url.params.get_list("sort[field]") == [sort]


@pytest.mark.parametrize(
    "capability",
    [
        "ens_reverse_lookup",
        "wallet_age_check",
        "wallet_balance_lookup",
        "wallet_transactions_lookup",
        "gas_price_check",
        "fear_greed_index",
        "protocol_tvl_lookup",
        "protocol_fees_lookup",
        "stablecoin_flow_check",
        "vasp_verify",
        "vasp_non_compliant_check",
    ],
)
def test_paid_strale_lookup_without_a_price_cap_is_refused_before_sending(capability: str) -> None:
    endpoint = f"strale.{capability}"
    recorder = Recorder()
    with WebRouter(data_api_credentials={"strale": {"api_key": "test-key"}}) as router:
        _wire(router, recorder)
        params = router.data_api_endpoint(endpoint).params
        inputs = {name: params[name].example for name in ("capability_slug", "inputs")}
        with pytest.raises(MissingParameterError) as raised:
            router.call_data_api(endpoint, inputs)

    assert raised.value.parameters == ["max_price_cents"]
    assert recorder.requests == []


def test_fund_momentum_matching_requires_a_key() -> None:
    recorder = Recorder()
    params = {"description": "Climate hardware, pre-seed, Europe"}
    with WebRouter() as router:
        _wire(router, recorder)
        with pytest.raises(ConfigurationError, match="FUND_MOMENTUM_API_KEY"):
            router.call_data_api("fund-momentum.match", params)
        assert recorder.requests == []

        router.call_data_api("fund-momentum.funds.search", {"stage": "pre_seed", "country": "Germany"})
        assert "X-API-Key" not in recorder.last.headers

    with WebRouter(data_api_credentials={"fund-momentum": {"api_key": "test-key"}}) as router:
        _wire(router, recorder)
        router.call_data_api("fund-momentum.match", params)
        assert recorder.last.method == "POST"
        assert recorder.last.url.path == "/_api/v1/match"
        assert recorder.last.headers["X-API-Key"] == "test-key"


def test_vendor_request_reaches_paths_the_catalog_does_not_name() -> None:
    recorder = Recorder()
    with WebRouter(data_api_credentials=DATADOG) as router:
        _wire(router, recorder)
        router.data_api_request("datadog", "GET", "/api/v2/users", query={"page[size]": 2})
        with pytest.raises(VendorWriteRefusedError):
            router.data_api_request("datadog", "DELETE", "/api/v1/monitor/1")

    assert recorder.last.url.path == "/api/v2/users"
    assert recorder.last.url.params["page[size]"] == "2"


@pytest.mark.parametrize(
    ("endpoint", "params"),
    [
        ("boe.laws.get", {"id": "BOE-A-1889-4763"}),
        ("boe.laws.metadata_eli", {"id": "BOE-A-1889-4763"}),
        ("boe.laws.text", {"id": "BOE-A-1889-4763"}),
        ("boe.laws.text_block", {"id": "BOE-A-1889-4763", "id_bloque": "a1"}),
    ],
)
def test_boe_xml_only_law_endpoints_send_xml_accept(endpoint: str, params: dict[str, str]) -> None:
    recorder = Recorder()
    with WebRouter() as router:
        _wire(router, recorder)
        router.call_data_api(endpoint, params)
    assert recorder.last.headers.get_list("Accept") == ["application/xml"]


def test_boe_law_metadata_accepts_json() -> None:
    recorder = Recorder()
    with WebRouter() as router:
        _wire(router, recorder)
        router.call_data_api("boe.laws.metadata", {"id": "BOE-A-1889-4763", "accept": "application/json"})
    assert recorder.last.headers.get_list("Accept") == ["application/json"]


def test_google_ads_writes_are_gated_and_reads_pass(ads_with_a_write: None) -> None:
    credentials = {
        "google-ads": {
            "developer_token": "dev",
            "client_id": "cid",
            "client_secret": "cs",
            "refresh_token": "rt",
            "login_customer_id": "9998887777",
        }
    }

    class GoogleToken(Recorder):
        def __call__(self, request: httpx.Request) -> httpx.Response:
            if request.url.host == "oauth2.googleapis.com":
                self.requests.append(request)
                return httpx.Response(200, json={"access_token": "ya29.x", "expires_in": 3599})
            return super().__call__(request)

        @property
        def last(self) -> httpx.Request:
            return [r for r in self.requests if r.url.host != "oauth2.googleapis.com"][-1]

    recorder = GoogleToken()
    with WebRouter(data_api_credentials=credentials) as router:
        _wire(router, recorder)
        router.call_data_api(
            "google-ads.query", {"customer_id": "1234567890", "query": "SELECT campaign.name FROM campaign"}
        )
        sent = recorder.last
        assert str(sent.url) == "https://googleads.googleapis.com/v26/customers/1234567890/googleAds:search"
        assert sent.headers["Authorization"] == "Bearer ya29.x"
        assert sent.headers["developer-token"] == "dev"
        assert sent.headers["login-customer-id"] == "9998887777"

        budget = {"customer_id": "1234567890", "operations": [], "validateOnly": True}
        with pytest.raises(VendorWriteRefusedError):
            router.call_data_api("google-ads.campaign_budgets.mutate", budget)
        router.call_data_api("google-ads.campaign_budgets.mutate", budget, allow_writes=True)
        assert recorder.last.url.path.endswith("/campaignBudgets:mutate")


async def test_async_router() -> None:
    recorder = Recorder()
    async with AsyncWebRouter(data_api_credentials=DATADOG) as router:
        _wire(router, recorder)
        response = await router.call_data_api("datadog.auth.validate")
        raw = await router.data_api_request("datadog", "GET", "/api/v1/validate")

    assert response.status_code == raw.status_code == 200
    assert recorder.last.url.host == "api.datadoghq.com"
