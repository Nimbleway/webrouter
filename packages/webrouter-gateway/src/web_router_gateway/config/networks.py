"""Address ranges as the Gateway compares them: an IPv4-mapped IPv6 range is read as its IPv4 range.

Client addresses in the IPv4-mapped form become IPv4 before any check, and only addresses of one
version match, so every range is converted the same way before it is checked or used. A size check
must run on the converted range: ``::ffff:0:0/96`` is every IPv4 address.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

IpAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IpNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network
MAPPED_PREFIX = 96  # ::ffff:0:0/96 holds the IPv4-mapped addresses
MSG_NOT_A_RANGE = "{entry} is not an IP address or CIDR range"


def parse_network(text: str) -> IpNetwork:
    """An address or CIDR range, IPv4-mapped ranges as IPv4; raises ``ValueError``."""
    network = ipaddress.ip_network(text.strip(), strict=False)
    mapped = network.network_address.ipv4_mapped if isinstance(network, ipaddress.IPv6Network) else None
    if mapped is not None and network.prefixlen >= MAPPED_PREFIX:
        return ipaddress.IPv4Network((mapped, network.prefixlen - MAPPED_PREFIX))
    return network


def checked_network(entry: str, too_wide: str) -> IpNetwork:
    """:func:`parse_network`, refusing a range that covers every address with ``too_wide``."""
    try:
        network = parse_network(entry)
    except ValueError:
        raise ValueError(MSG_NOT_A_RANGE.format(entry=entry)) from None
    if network.prefixlen == 0:
        raise ValueError(too_wide.format(entry=entry))
    return network


class Unresolved(StrEnum):
    NO_PEER = "no_peer"  # the server gave no socket address (a Unix socket, a test client)
    UNTRUSTED_PEER = "untrusted_peer"  # forwarded mode, and the peer is not a trusted proxy
    MISSING_HEADER = "missing_header"  # a trusted proxy sent no X-Forwarded-For
    MALFORMED_HOP = "malformed_hop"  # a hop that had to be read is not an IP address
    NO_CLIENT = "no_client"  # every hop is a trusted proxy
    TOO_MANY_HOPS = "too_many_hops"  # more than MAX_TRUSTED_HOPS trusted proxies, so the walk stopped


@dataclass(frozen=True)
class ClientAddress:
    """The resolved client, or ``None`` with the reason."""

    address: IpAddress | None
    reason: Unresolved | None = None


def contains(ranges: Iterable[IpNetwork], address: IpAddress) -> bool:
    """Whether ``address`` is in one of ``ranges``; an address never matches a range of the other version."""
    return any(address in network for network in ranges)
