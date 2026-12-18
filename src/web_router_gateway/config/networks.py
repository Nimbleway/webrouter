"""Address ranges as the Gateway compares them: an IPv4-mapped IPv6 range is read as its IPv4 range.

Client addresses in the IPv4-mapped form become IPv4 before any check, and only addresses of one
version match, so every range is converted the same way before it is checked or used. A size check
must run on the converted range: ``::ffff:0:0/96`` is every IPv4 address.
"""

from __future__ import annotations

import ipaddress

IpNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
MAPPED_PREFIX = 96  # ::ffff:0:0/96 holds the IPv4-mapped addresses


def parse_network(text: str) -> IpNetwork:
    """An address or CIDR range, IPv4-mapped ranges as IPv4; raises ``ValueError``."""
    network = ipaddress.ip_network(text.strip(), strict=False)
    mapped = network.network_address.ipv4_mapped if isinstance(network, ipaddress.IPv6Network) else None
    if mapped is not None and network.prefixlen >= MAPPED_PREFIX:
        return ipaddress.IPv4Network((mapped, network.prefixlen - MAPPED_PREFIX))
    return network
