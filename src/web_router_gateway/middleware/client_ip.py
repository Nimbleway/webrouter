"""Find a request's client address the same way for REST and MCP, before any paid planning.

``direct`` mode, the default, uses the socket peer and ignores every forwarding header. ``forwarded``
mode reads ``X-Forwarded-For`` only when the socket peer is a trusted proxy: it joins repeated fields
in wire order, walks the hops right to left, skips trusted proxies and stops at the first untrusted
address, which is the client. Hops farther left are the client's own claims and are never read.

When no client can be established, the address is ``None`` and ``reason`` says why. The proxy's own
address is never put in its place, and no other header is consulted.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

from web_router_gateway.config.schema_server import ClientIp

IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IpNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
FORWARDED_FOR = b"x-forwarded-for"
MAPPED_PREFIX = 96  # ::ffff:0:0/96 holds the IPv4-mapped addresses


class Unresolved(StrEnum):
    NO_PEER = "no_peer"  # the server gave no socket address (a Unix socket, a test client)
    UNTRUSTED_PEER = "untrusted_peer"  # forwarded mode, and the peer is not a trusted proxy
    MISSING_HEADER = "missing_header"  # a trusted proxy sent no X-Forwarded-For
    MALFORMED_HOP = "malformed_hop"  # a hop that had to be read is not an IP address
    NO_CLIENT = "no_client"  # every hop is a trusted proxy


@dataclass(frozen=True)
class ClientAddress:
    """The resolved client, or ``None`` with the reason; ``peer`` is the socket address as received."""

    address: IpAddress | None
    peer: str | None
    reason: Unresolved | None = None


def parse_ip(text: str) -> IpAddress | None:
    """A bare IPv4 or IPv6 address, or ``None``; an IPv4-mapped IPv6 address becomes its IPv4 form."""
    try:
        address = ipaddress.ip_address(text.strip())
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


def parse_network(text: str) -> IpNetwork:
    """An address or CIDR range; raises ``ValueError``. An IPv4-mapped IPv6 range becomes IPv4,
    as :func:`parse_ip` turns mapped addresses into IPv4 and only same-version addresses match."""
    network = ipaddress.ip_network(text.strip(), strict=False)
    mapped = network.network_address.ipv4_mapped if isinstance(network, ipaddress.IPv6Network) else None
    if mapped is not None and network.prefixlen >= MAPPED_PREFIX:
        return ipaddress.IPv4Network((mapped, network.prefixlen - MAPPED_PREFIX))
    return network


def networks(ranges: Iterable[str]) -> tuple[IpNetwork, ...]:
    return tuple(parse_network(entry) for entry in ranges)


def contains(ranges: Iterable[IpNetwork], address: IpAddress) -> bool:
    return any(address.version == network.version and address in network for network in ranges)


class ClientIpResolver:
    def __init__(self, config: ClientIp) -> None:
        self.mode = config.mode
        self.trusted = networks(config.trusted_proxies)

    def resolve(self, peer: str | None, headers: Iterable[tuple[bytes, bytes]]) -> ClientAddress:
        peer_address = parse_ip(peer) if peer else None
        if peer_address is None:
            return ClientAddress(None, peer, Unresolved.NO_PEER)
        if self.mode == "direct":
            return ClientAddress(peer_address, peer)
        if not contains(self.trusted, peer_address):
            return ClientAddress(None, peer, Unresolved.UNTRUSTED_PEER)
        fields = [value.decode("latin-1") for name, value in headers if name.lower() == FORWARDED_FOR]
        if not fields:
            return ClientAddress(None, peer, Unresolved.MISSING_HEADER)
        return self._walk(",".join(fields).split(","), peer)

    def _walk(self, hops: list[str], peer: str | None) -> ClientAddress:
        for hop in reversed(hops):
            address = parse_ip(hop)
            if address is None:
                return ClientAddress(None, peer, Unresolved.MALFORMED_HOP)
            if not contains(self.trusted, address):
                return ClientAddress(address, peer)
        return ClientAddress(None, peer, Unresolved.NO_CLIENT)
