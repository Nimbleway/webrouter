"""With private addresses allowed, no spelling of a metadata address or of loopback opens what stays refused.

``WEB_ROUTER_MCP_PRIVATE_URLS=on`` leaves two refusals: cloud metadata and the session's own debugging endpoint.
Two metadata addresses are not link-local, so only the address list catches them, however they are written.
"""

from __future__ import annotations

import pytest

from web_router.constants import MCP_MSG_BROWSER_REFUSED_CDP, MCP_MSG_BROWSER_REFUSED_METADATA
from web_router.constants_urls import MSG_URL_METADATA, MSG_URL_NO_HOST
from web_router.mcp.navigation import NavigationPolicy
from web_router.routing.url_policy import public_as_written

POLICY = NavigationPolicy.for_session("ws://127.0.0.1:9333/devtools/browser/abc", allow_files=False, allow_private=True)


@pytest.mark.parametrize(
    "host",
    [
        "[fd00:ec2:0:0:0:0:0:254]",
        "1684301000",  # 100.100.100.200, as one number
        "[::ffff:6464:64c8]",  # the same, IPv4-mapped: Chromium sends this one as it stands
    ],
)
def test_every_spelling_of_a_metadata_address_is_refused_as_metadata(host: str) -> None:
    url = f"http://{host}/latest/meta-data/"
    assert POLICY.refusal(url) == MCP_MSG_BROWSER_REFUSED_METADATA
    assert public_as_written(url) == MSG_URL_METADATA


def test_a_name_that_resolves_to_a_mapped_metadata_address_is_refused() -> None:
    reason = POLICY.resolved_refusal("http://alias.example/", ["::ffff:100.100.100.200"])
    assert reason == MCP_MSG_BROWSER_REFUSED_METADATA


@pytest.mark.parametrize(
    ("url", "websocket"),
    [
        ("http://foo.localhost:9333/json/list", False),
        ("http://foo.localhost.:9333/json/list", False),
        ("ws://a.b.localhost:9333/devtools/browser/abc", True),
    ],
)
def test_a_localhost_subdomain_is_the_debugging_endpoint_too(url: str, websocket: bool) -> None:
    # Chromium answers *.localhost with loopback itself, so the name need not resolve here to reach the port.
    assert POLICY.refusal(url, websocket=websocket) == MCP_MSG_BROWSER_REFUSED_CDP


@pytest.mark.parametrize(
    "url",
    [
        "http://foo.localhost:8000/",  # a dev server: another port than the debugger's
        "http://100.100.100.201/",  # the metadata address's neighbour, on a CGNAT network
        "http://[fd00:ec2::255]/",
        "http://notlocalhost:9333/",
    ],
)
def test_private_addresses_the_operator_allowed_stay_open(url: str) -> None:
    assert POLICY.refusal(url) is None


def test_a_debugging_endpoint_named_under_localhost_is_refused_by_address() -> None:
    policy = NavigationPolicy.for_session("ws://foo.localhost:9333/x", allow_files=False, allow_private=True)
    assert policy.refusal("http://127.0.0.1:9333/json/list") == MCP_MSG_BROWSER_REFUSED_CDP


def test_a_url_with_no_host_is_refused() -> None:
    # A browser takes the first path segment as the host; urlsplit reads none, so nothing was judged.
    assert POLICY.refusal("http:///169.254.169.254/latest/") == MSG_URL_NO_HOST
