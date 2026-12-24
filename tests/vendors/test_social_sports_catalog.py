"""Check the shipped social catalog's request settings with a local transport."""

from __future__ import annotations

from contextlib import closing

import httpx
import pytest

from tests.vendors.conftest import Recorder
from web_router.constants_vendors import VENDOR_HTTP_TIMEOUT
from web_router.vendors.caller import VendorCaller
from web_router.vendors.catalog import builtin_catalog
from web_router.vendors.plan import endpoint_plan, raw_plan


@pytest.mark.parametrize(
    ("instance", "token_instance", "authorized"),
    [
        ("mastodon.social", "mastodon.social", True),
        ("mas.to", "mas.to", True),
        ("fosstodon.org", "mastodon.social", False),
        ("mastodon.social", None, False),
    ],
)
def test_mastodon_raw_requests_use_the_token_only_on_its_instance(
    instance: str, token_instance: str | None, authorized: bool
) -> None:
    settings = {"instance": instance, "token": "example-token"}
    if token_instance is not None:
        settings["token_instance"] = token_instance
    recorder = Recorder()
    with closing(VendorCaller({"mastodon": settings}, transport=httpx.MockTransport(recorder))) as caller:
        plan = raw_plan(
            "mastodon", "GET", "/api/v2/search", query={"q": "mastodon"}, body=None, headers=None, host=None
        )
        caller.send(plan)
    assert recorder.last.url.host == instance
    assert recorder.last.headers.get("authorization") == ("Bearer example-token" if authorized else None)


def test_mastodon_token_instance_from_environment_matches_the_default(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MASTODON_ACCESS_TOKEN", "example-token")
    monkeypatch.setenv("MASTODON_TOKEN_INSTANCE", "mastodon.social")
    recorder = Recorder()
    with closing(VendorCaller(None, transport=httpx.MockTransport(recorder))) as caller:
        caller.send(raw_plan("mastodon", "GET", "/api/v2/search", query=None, body=None, headers=None, host=None))
    assert recorder.last.url.host == "mastodon.social"
    assert recorder.last.headers["authorization"] == "Bearer example-token"


def test_mastodon_named_reads_exclude_the_configured_token() -> None:
    recorder = Recorder()
    settings = {"instance": "mas.to", "token_instance": "mas.to", "token": "example-token"}
    with closing(VendorCaller({"mastodon": settings}, transport=httpx.MockTransport(recorder))) as caller:
        caller.send(endpoint_plan("mastodon.search.v2", {"q": "mastodon"}))
    assert recorder.last.url.host == "mas.to"
    assert "authorization" not in recorder.last.headers
    assert all(endpoint.credentials == [] for endpoint in builtin_catalog().vendor("mastodon").endpoints)


@pytest.mark.parametrize(
    "params",
    [
        {"keyword": "project management tool", "platform": "reddit"},
        {"keyword": "shopify", "platform": "projects", "depth": "fast"},
        {"keyword": "release notes", "platform": "hackernews", "depth": "deep"},
    ],
)
def test_buska_mentions_search_uses_its_documented_timeout(params: dict[str, str]) -> None:
    recorder = Recorder()
    with closing(
        VendorCaller({"buska": {"api_key": "example-key"}}, transport=httpx.MockTransport(recorder))
    ) as caller:
        caller.send(endpoint_plan("buska.mentions.search", params))
        assert recorder.last.extensions["timeout"]["read"] == 180
        assert recorder.body() == params
        caller.send(endpoint_plan("buska.usage.get", {}))
        assert recorder.last.extensions["timeout"]["read"] == VENDOR_HTTP_TIMEOUT
