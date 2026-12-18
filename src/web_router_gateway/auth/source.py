"""A key's address ranges: checked when the key is minted, enforced on every call it makes.

A key with no ranges accepts any client. A key with ranges is refused with 403 unless the call's
client address, as :mod:`web_router_gateway.middleware.client_ip` resolved it, is inside one of them.
A client that cannot be established (an untrusted peer in forwarded mode, a missing header, a
malformed hop, only trusted hops) is refused too: the proxy's own address is never used instead.
"""

from __future__ import annotations

import ipaddress
import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING

from web_router_gateway.auth.errors import AuthCode, AuthError
from web_router_gateway.middleware.client_ip import ClientAddress, IpNetwork, contains

if TYPE_CHECKING:  # records imports this module, and authenticate imports records
    from web_router_gateway.auth.authenticate import Principal

MSG_BAD_RANGE = "{entry} is not an IP address or CIDR range"
MSG_ALL_ADDRESSES = "{entry} allows every address; leave the key without ranges instead"

log = logging.getLogger(__name__)


def key_ranges(entries: Iterable[str]) -> tuple[str, ...]:
    """The ranges in their normal form, each once; raises ``ValueError`` naming a bad one."""
    ranges: dict[str, None] = {}
    for entry in entries:
        try:
            network = ipaddress.ip_network(entry.strip(), strict=False)
        except ValueError:
            raise ValueError(MSG_BAD_RANGE.format(entry=entry)) from None
        if network.prefixlen == 0:
            raise ValueError(MSG_ALL_ADDRESSES.format(entry=entry))
        ranges[str(network)] = None
    return tuple(ranges)


def admit(principal: Principal, client: ClientAddress | None) -> None:
    """Raise ``ip_not_allowed`` when ``principal`` is restricted and ``client`` is not inside its ranges."""
    if not principal.allowed_cidrs:
        return
    if client is None or client.address is None:
        reason = client.reason.value if client is not None and client.reason else "not_resolved"
        raise _refuse(principal, reason)
    if not contains(_stored(principal.allowed_cidrs), client.address):
        raise _refuse(principal, "outside_ranges")


def _stored(entries: tuple[str, ...]) -> tuple[IpNetwork, ...]:
    """A range that no longer parses admits no one; the key's other ranges still apply."""
    networks: list[IpNetwork] = []
    for entry in entries:
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            log.warning("a stored address range does not parse and admits no client")
    return tuple(networks)


def _refuse(principal: Principal, reason: str) -> AuthError:
    log.info("refused a restricted key's call: %s (key id %s)", reason, principal.kid)
    return AuthError(AuthCode.IP_NOT_ALLOWED)
