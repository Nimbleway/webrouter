"""A Nimble client's copies and pools, and a caller's own client in each form it may come."""

from __future__ import annotations

import asyncio
import sys
import types
import warnings
from typing import Any

import httpx
import pytest

from web_router.providers._nimble_adopt import adopt
from web_router.providers._nimble_base import OMIT
from web_router.providers._nimble_http import NimbleClient
from web_router.providers.nimble import NimbleProvider, NimbleResearchProvider


def test_close_leaves_a_given_pool_open_and_closes_its_own() -> None:
    given = httpx.Client()
    _client_of_given = NimbleClient(http_client=given)
    own = NimbleClient()

    _client_of_given.close()
    own.close()

    assert not given.is_closed
    assert own.is_closed()


def test_a_copy_lays_changes_over_the_settings_on_the_same_pool() -> None:
    client = NimbleClient(api_key="k", timeout=30, default_headers={"a": "1"})

    copied = client.copy(timeout=5, default_headers={"b": "2"})

    assert (copied.api_key, copied.timeout, copied.default_headers) == ("k", 5, {"a": "1", "b": "2"})
    assert copied._http is client._http


class _SdkLike:
    """The public settings ``AsyncNimble`` from Nimble's own package exposes, and a pool it keeps private."""

    class Omit:
        pass

    def __init__(self) -> None:
        self.api_key = "sdk-key"
        self.base_url = httpx.URL("https://nimble.example/")
        self.timeout = 12.0
        self.max_retries = 4
        self.default_headers = {"Authorization": "Bearer sdk-key", "X-Stainless-Lang": self.Omit()}
        self._client = httpx.AsyncClient()

    def with_options(self, **_: Any) -> _SdkLike:
        return self


@pytest.fixture(params=["installed", "absent"])
def sdk(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> str:
    """Each case runs with Nimble's own package importable and with it blocked: neither may matter."""
    blocked = None if request.param == "absent" else types.ModuleType("nimble_python")
    monkeypatch.setitem(sys.modules, "nimble_python", blocked)
    return str(request.param)


def test_a_caller_s_own_sdk_client_is_read_through_its_public_settings_with_a_warning(sdk: str) -> None:
    given = _SdkLike()

    with pytest.warns(FutureWarning, match=r"httpx\.AsyncClient"):
        client = adopt(given)

    assert (client.api_key, str(client.base_url), client.timeout, client.max_retries) == (
        "sdk-key",
        "https://nimble.example/",
        12.0,
        4,
    )
    assert client.default_headers["X-Stainless-Lang"] is OMIT
    assert client._http is not given._client, "its private pool is left alone"


def test_an_httpx_client_is_sent_through_as_it_is_and_anything_else_is_refused(sdk: str) -> None:
    pool = httpx.AsyncClient(base_url="https://proxy.example", timeout=9)

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        client = adopt(pool)

    assert (client._http, str(client.base_url), client.timeout) == (pool, "https://proxy.example", httpx.Timeout(9))
    assert adopt(client) is client
    with pytest.raises(TypeError, match=r"httpx\.AsyncClient"):
        adopt(object())


def test_research_on_a_caller_s_httpx_client_waits_nimble_s_three_minutes_not_httpx_s_five_seconds() -> None:
    provider = NimbleResearchProvider(async_client=httpx.AsyncClient(headers={"Authorization": "Bearer u"}))

    assert provider._research_timeout == 180


def test_closing_a_provider_closes_the_pool_built_for_an_sdk_client_and_never_a_caller_s() -> None:
    with pytest.warns(FutureWarning):
        from_sdk = NimbleProvider(async_client=_SdkLike(), timeout=5)
    callers = httpx.AsyncClient()
    on_httpx = NimbleProvider(async_client=callers)

    asyncio.run(from_sdk.aclose())
    asyncio.run(on_httpx.aclose())

    assert from_sdk._async_client.is_closed()
    assert not callers.is_closed
