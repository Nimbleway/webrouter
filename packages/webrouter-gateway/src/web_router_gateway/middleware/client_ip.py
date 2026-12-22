"""Find a request's client address the same way for REST and MCP, before any paid planning.

``direct`` mode, the default, uses the socket peer and ignores every forwarding header. ``forwarded``
mode reads ``X-Forwarded-For`` only when the socket peer is a trusted proxy: it joins repeated fields
in wire order, walks the hops right to left, skips trusted proxies and stops at the first untrusted
address, which is the client. Hops farther left are the client's own claims and are never read.

When no client can be established, the address is ``None`` and ``reason`` says why. The proxy's own
address is never put in its place, and no other header is consulted.

uvicorn's ``proxy_headers`` walks the same way but fails open where a key check must not: it keeps an
untrusted peer as the client, falls back to the leftmost hop when every hop is trusted, and passes a
malformed hop through as the client's address.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable

from web_router_gateway.config.networks import ClientAddress, IpAddress, Unresolved, contains, parse_network
from web_router_gateway.config.schema_server import ClientIp

FORWARDED_FOR = b"x-forwarded-for"


def parse_ip(text: str) -> IpAddress | None:
    """A bare IPv4 or IPv6 address, or ``None``; an IPv4-mapped IPv6 address becomes its IPv4 form."""
    try:
        address = ipaddress.ip_address(text.strip())
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped is not None:
        return address.ipv4_mapped
    return address


class ClientIpResolver:
    def __init__(self, config: ClientIp) -> None:
        self.mode = config.mode
        self.trusted = tuple(parse_network(entry) for entry in config.trusted_proxies)

    def resolve(self, peer: str | None, headers: Iterable[tuple[bytes, bytes]]) -> ClientAddress:
        peer_address = parse_ip(peer) if peer else None
        if peer_address is None:
            return ClientAddress(None, Unresolved.NO_PEER)
        if self.mode == "direct":
            return ClientAddress(peer_address)
        if not contains(self.trusted, peer_address):
            return ClientAddress(None, Unresolved.UNTRUSTED_PEER)
        fields = [value.decode("latin-1") for name, value in headers if name.lower() == FORWARDED_FOR]
        if not fields:
            return ClientAddress(None, Unresolved.MISSING_HEADER)
        return self._walk(",".join(fields).split(","))

    def _walk(self, hops: list[str]) -> ClientAddress:
        for hop in reversed(hops):
            address = parse_ip(hop)
            if address is None:
                return ClientAddress(None, Unresolved.MALFORMED_HOP)
            if not contains(self.trusted, address):
                return ClientAddress(address)
        return ClientAddress(None, Unresolved.NO_CLIENT)
