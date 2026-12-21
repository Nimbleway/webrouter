"""``use_environment=False`` for data APIs: credentials and settings come from ``data_api_credentials`` only.

Every Datadog variable is set to a poisoned value first; a router with the switch off must never send one.
"""

from __future__ import annotations

import asyncio

import httpx
import pytest

from tests.vendors.conftest import Recorder
from web_router import AsyncWebRouter, WebRouter
from web_router._environment import environment
from web_router.exceptions import ConfigurationError
from web_router.vendors.caller import VendorCaller
from web_router.vendors.catalog import get_catalog
from web_router.vendors.credentials import EnvCredentials, MappingCredentials, credential_source
from web_router.vendors.values import missing_error

POISON = "poisoned-from-environment"
POISONED_SITE = "datadoghq.eu"
DEFAULT_HOST = "api.datadoghq.com"
ALICE = {"datadog": {"api_key": "alice-api", "app_key": "alice-app"}}
BOB = {"datadog": {"api_key": "bob-api", "app_key": "bob-app"}}
ENDPOINT = "datadog.monitors.list"


@pytest.fixture(autouse=True)
def poisoned(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every variable Datadog's file names, credential or setting, set in the environment."""
    vendor = get_catalog().vendor("datadog")
    for spec in vendor.auth.credentials.values():
        for variable in spec.env:
            monkeypatch.setenv(variable, POISON)
    for variable in vendor.settings["site"].env:
        monkeypatch.setenv(variable, POISONED_SITE)


def _recorded(router: WebRouter | AsyncWebRouter, recorder: Recorder) -> VendorCaller:
    """The router's own caller, built as a call would build it, sending to ``recorder``."""
    caller = router._caller()
    caller._transport = httpx.MockTransport(recorder)
    caller._async_transport = httpx.MockTransport(recorder)
    return caller


def _keys(request: httpx.Request) -> tuple[str | None, str | None]:
    return request.headers.get("DD-API-KEY"), request.headers.get("DD-APPLICATION-KEY")


def test_a_source_passed_in_is_used_as_it_is() -> None:
    mine = EnvCredentials()

    assert credential_source(mine, use_environment=False) is mine


def test_two_principals_alternating_each_send_only_their_own_keys() -> None:
    recorder = Recorder()
    alice = WebRouter(router=None, data_api_credentials=ALICE, use_environment=False)
    bob = WebRouter(router=None, data_api_credentials=BOB, use_environment=False)
    with alice, bob:
        _recorded(alice, recorder)
        _recorded(bob, recorder)
        for router in (alice, bob, alice, bob):
            router.call_data_api(ENDPOINT)
            router.data_api_request("datadog", "GET", "/api/v2/users")

    sent = [_keys(request) for request in recorder.requests]
    alice_keys, bob_keys = ("alice-api", "alice-app"), ("bob-api", "bob-app")
    assert sent == [alice_keys, alice_keys, bob_keys, bob_keys] * 2
    assert {request.url.host for request in recorder.requests} == {DEFAULT_HOST}
    assert not any(POISON in str(request.headers) or POISON in str(request.url) for request in recorder.requests)


async def test_two_async_principals_at_once_each_send_only_their_own_keys() -> None:
    recorders = {"alice": Recorder(), "bob": Recorder()}
    alice = AsyncWebRouter(router=None, data_api_credentials=ALICE, use_environment=False)
    bob = AsyncWebRouter(router=None, data_api_credentials=BOB, use_environment=False)
    async with alice, bob:
        _recorded(alice, recorders["alice"])
        _recorded(bob, recorders["bob"])
        await asyncio.gather(*(router.call_data_api(ENDPOINT) for router in (alice, bob, alice, bob)))

    assert {_keys(request) for request in recorders["alice"].requests} == {("alice-api", "alice-app")}
    assert {_keys(request) for request in recorders["bob"].requests} == {("bob-api", "bob-app")}
    assert len(recorders["alice"].requests) == len(recorders["bob"].requests) == 2


@pytest.mark.parametrize(
    "passed",
    [None, {"datadog": {"api_key": "alice-api"}}, {"other": {"api_key": "alice-api"}}],
    ids=["nothing", "one-of-two", "another-vendor"],
)
def test_a_missing_secret_fails_closed_before_anything_is_sent(passed: dict[str, dict[str, str]] | None) -> None:
    recorder = Recorder()
    with WebRouter(router=None, data_api_credentials=passed, use_environment=False) as router:
        _recorded(router, recorder)
        with pytest.raises(ConfigurationError, match="datadog needs"):
            router.call_data_api(ENDPOINT)
        with pytest.raises(ConfigurationError, match="datadog needs"):
            router.data_api_request("datadog", "GET", "/api/v2/users")

    assert recorder.requests == []


async def _missing_messages(use_environment: bool) -> list[str]:
    """The error each data API path, sync and async, raises for a missing Datadog key; nothing is sent."""
    recorder = Recorder()
    messages = []
    with WebRouter(router=None, use_environment=use_environment) as router:
        _recorded(router, recorder)
        for call in (lambda: router.call_data_api(ENDPOINT), lambda: router.data_api_request("datadog", "GET", "/")):
            with pytest.raises(ConfigurationError) as raised:
                call()
            messages.append(str(raised.value))
    async with AsyncWebRouter(router=None, use_environment=use_environment) as arouter:
        _recorded(arouter, recorder)
        for acall in (lambda: arouter.call_data_api(ENDPOINT), lambda: arouter.data_api_request("datadog", "GET", "/")):
            with pytest.raises(ConfigurationError) as raised:
                await acall()
            messages.append(str(raised.value))
    assert recorder.requests == []
    return messages


async def test_a_missing_secret_off_points_to_data_api_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """Setting a variable would change nothing on this router, so the error must not say to; the default's does."""
    for message in await _missing_messages(use_environment=False):
        assert "use_environment=False" in message
        assert "data_api_credentials={'datadog': {'api_key': ...}}" in message
        assert "DD_API_KEY" not in message
        assert "provider_config" not in message
    for variable in get_catalog().vendor("datadog").auth.credentials["api_key"].env:
        monkeypatch.delenv(variable)
    for message in await _missing_messages(use_environment=True):
        assert "Set DD_API_KEY or DATADOG_API_KEY in your environment or .env file" in message
        assert "use_environment=False" not in message


def test_other_vendors_off_point_to_data_api_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """fec's key description names DEMO_KEY, read as a variable; NWS's header renders a setting after the keys."""
    monkeypatch.setenv("NWS_USER_AGENT", POISON)
    with environment(False):
        fec = str(missing_error(get_catalog().vendor("fec"), "api_key"))
    recorder = Recorder()
    with WebRouter(router=None, use_environment=False) as router:
        _recorded(router, recorder)
        with pytest.raises(ConfigurationError) as raised:
            router.call_data_api("nws.points.get", {"latitude": 39.7, "longitude": -97.0})

    assert "data_api_credentials={'fec': {'api_key': ...}}" in fec
    assert "provider_config" not in fec
    assert "data_api_credentials={'nws': {'user_agent': ...}}" in str(raised.value)
    assert "NWS_USER_AGENT" not in str(raised.value)
    assert recorder.requests == []


def test_listing_off_counts_only_what_was_passed() -> None:
    with WebRouter(router=None, use_environment=False) as off, WebRouter(router=None) as on:
        assert "datadog" not in {row.vendor for row in off.data_apis(configured=True)}
        assert "datadog" in {row.vendor for row in on.data_apis(configured=True)}
    with WebRouter(router=None, data_api_credentials=ALICE, use_environment=False) as alice:
        assert "datadog" in {row.vendor for row in alice.data_apis(configured=True)}


def test_the_default_router_still_reads_the_environment() -> None:
    """Standalone use is unchanged: with no switch, the environment's keys and site are sent."""
    recorder = Recorder()
    with WebRouter(router=None) as router:
        _recorded(router, recorder)
        router.call_data_api(ENDPOINT)

    assert _keys(recorder.last) == (POISON, POISON)
    assert recorder.last.url.host == f"api.{POISONED_SITE}"


def test_a_router_rebuilt_keeping_credentials_stays_off() -> None:
    """The MCP server's rebuild after a ``.env`` load hands passed credentials on; the switch is the new router's."""
    first = WebRouter(router=None, data_api_credentials=ALICE, use_environment=False)
    second = WebRouter(router=None, use_environment=False)
    with first, second:
        source = second.keeping_vendor_credentials_of(first).vendor_credential_source()
    assert source.get("datadog", "app_key", ["DD_APPLICATION_KEY"]) == "alice-app"
    assert isinstance(source, MappingCredentials)


def test_an_optional_token_off_is_left_off_not_taken_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """GitHub's token is optional, so nothing would raise: an environment token sent here would leak silently."""
    for variable in get_catalog().vendor("github").auth.credentials["token"].env:
        monkeypatch.setenv(variable, POISON)
    recorder = Recorder()
    with WebRouter(router=None, use_environment=False) as off, WebRouter(router=None) as on:
        _recorded(off, recorder)
        off.call_data_api("github.repos.get", {"owner": "octo", "repo": "demo"})
        assert "Authorization" not in recorder.last.headers
        _recorded(on, recorder)
        on.call_data_api("github.repos.get", {"owner": "octo", "repo": "demo"})
        assert recorder.last.headers["Authorization"] == f"Bearer {POISON}"
