"""The client-address rule: direct trusts no header; forwarded trusts only named proxies, right to left."""

from __future__ import annotations

import ipaddress

import pytest
from pydantic import ValidationError

from web_router_gateway.config.schema_server import ClientIp
from web_router_gateway.middleware import ClientIpResolver, Unresolved

PROXY = "10.0.0.5"  # the bundled reverse proxy, as Compose would name it
INNER_PROXY = "10.0.0.6"
CLIENT = "203.0.113.7"
FORGED = "198.51.100.1"

FORWARDED = ClientIp(mode="forwarded", trusted_proxies=("10.0.0.5/32", "10.0.0.6"))


def _xff(*values: str) -> list[tuple[bytes, bytes]]:
    return [(b"X-Forwarded-For", value.encode()) for value in values]


def _resolve(config: ClientIp, peer: str | None, *xff: str) -> tuple[str | None, Unresolved | None]:
    found = ClientIpResolver(config).resolve(peer, _xff(*xff))
    return (str(found.address) if found.address else None, found.reason)


def test_direct_mode_ignores_a_forged_header() -> None:
    assert _resolve(ClientIp(), CLIENT, FORGED) == (CLIENT, None)


def test_direct_mode_ignores_the_header_even_from_a_listed_proxy() -> None:
    config = ClientIp(mode="direct", trusted_proxies=(PROXY,))
    assert _resolve(config, PROXY, CLIENT) == (PROXY, None)


def test_the_default_is_direct_with_no_trusted_proxy() -> None:
    assert (ClientIp().mode, ClientIp().trusted_proxies) == ("direct", ())


def test_two_clients_behind_one_proxy_stay_apart() -> None:
    assert _resolve(FORWARDED, PROXY, CLIENT) == (CLIENT, None)
    assert _resolve(FORWARDED, PROXY, FORGED) == (FORGED, None)


def test_a_trusted_multi_hop_chain_resolves_to_the_first_untrusted_hop() -> None:
    assert _resolve(FORWARDED, PROXY, f"{CLIENT}, {INNER_PROXY}") == (CLIENT, None)


def test_a_spoofed_leftmost_entry_is_ignored() -> None:
    assert _resolve(FORWARDED, PROXY, f"{FORGED}, {CLIENT}") == (CLIENT, None)


def test_garbage_left_of_the_client_is_never_read() -> None:
    assert _resolve(FORWARDED, PROXY, f"not-an-ip, {CLIENT}") == (CLIENT, None)


def test_repeated_fields_are_joined_in_wire_order() -> None:
    assert _resolve(FORWARDED, PROXY, FORGED, f"{CLIENT}, {INNER_PROXY}") == (CLIENT, None)
    assert _resolve(FORWARDED, PROXY, CLIENT, FORGED) == (FORGED, None)
    assert _resolve(FORWARDED, PROXY, CLIENT, INNER_PROXY) == (CLIENT, None)


def test_an_untrusted_peer_is_not_believed_and_not_used() -> None:
    assert _resolve(FORWARDED, CLIENT, FORGED) == (None, Unresolved.UNTRUSTED_PEER)


def test_a_trusted_peer_without_the_header_resolves_nothing() -> None:
    assert _resolve(FORWARDED, PROXY) == (None, Unresolved.MISSING_HEADER)


@pytest.mark.parametrize("header", ["", " ", f"{CLIENT},", "1.2.3.4:5678", "[2001:db8::1]", "unknown"])
def test_a_malformed_hop_that_must_be_read_resolves_nothing(header: str) -> None:
    assert _resolve(FORWARDED, PROXY, header) == (None, Unresolved.MALFORMED_HOP)


def test_a_chain_of_only_trusted_hops_never_falls_back_to_a_proxy() -> None:
    assert _resolve(FORWARDED, PROXY, f"{INNER_PROXY}, {PROXY}") == (None, Unresolved.NO_CLIENT)


@pytest.mark.parametrize("peer", [None, "", "unix-socket"])
def test_no_usable_socket_peer_resolves_nothing(peer: str | None) -> None:
    assert _resolve(ClientIp(), peer)[1] is Unresolved.NO_PEER
    assert _resolve(FORWARDED, peer, CLIENT)[1] is Unresolved.NO_PEER


def test_source_nat_in_direct_mode_shows_the_nat_address() -> None:
    # Both clients reach the Gateway through one NAT address: direct mode cannot tell them apart.
    nat = "192.0.2.10"
    assert _resolve(ClientIp(), nat, CLIENT) == _resolve(ClientIp(), nat, FORGED) == (nat, None)


def test_ipv4_mapped_addresses_count_as_ipv4() -> None:
    assert _resolve(FORWARDED, f"::ffff:{PROXY}", f"::ffff:{CLIENT}") == (CLIENT, None)


def test_ipv6_hops_are_walked_like_ipv4() -> None:
    config = ClientIp(mode="forwarded", trusted_proxies=("2001:db8:1::/48",))
    assert _resolve(config, "2001:db8:1::5", "2001:db8:2::9, 2001:db8:1::7") == ("2001:db8:2::9", None)


def test_the_peer_is_kept_as_received() -> None:
    found = ClientIpResolver(FORWARDED).resolve(PROXY, _xff(CLIENT))
    assert (found.peer, found.address) == (PROXY, ipaddress.ip_address(CLIENT))


def test_an_ipv4_mapped_trusted_proxy_range_still_trusts_the_proxy() -> None:
    config = ClientIp(mode="forwarded", trusted_proxies=("::ffff:10.0.0.0/120",))
    assert _resolve(config, PROXY, CLIENT) == (CLIENT, None)


@pytest.mark.parametrize("proxy", ["::ffff:0:0/96", "::ffff:0.0.0.0/96"])
def test_a_mapped_range_that_trusts_every_ipv4_address_is_refused_at_startup(proxy: str) -> None:
    with pytest.raises(ValidationError, match="every"):
        ClientIp(mode="forwarded", trusted_proxies=(proxy,))


def test_the_resolver_never_trusts_every_address_even_unvalidated() -> None:
    config = ClientIp.model_construct(mode="forwarded", trusted_proxies=("::ffff:0:0/96",))
    with pytest.raises(ValueError, match="every address"):
        ClientIpResolver(config)
