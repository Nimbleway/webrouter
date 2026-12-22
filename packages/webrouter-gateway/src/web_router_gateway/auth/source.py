"""A key's address ranges, enforced on every call it makes; :func:`records.key_ranges` checks them at minting.

A key with no ranges accepts any client. A key with ranges is refused with 403 unless the call's
client address, as :mod:`web_router_gateway.middleware.client_ip` resolved it, is inside one of them.
A client that cannot be established (an untrusted peer in forwarded mode, a missing header, a
malformed hop, only trusted hops) is refused too: the proxy's own address is never used instead.
"""

from __future__ import annotations

import logging
from functools import lru_cache

from web_router_gateway.auth.authenticate import Principal
from web_router_gateway.auth.errors import AuthCode, AuthError
from web_router_gateway.config.networks import ClientAddress, IpNetwork, contains, parse_network

# Refusal reasons in the log, beside the resolver's own Unresolved values.
REASON_NO_CLIENT = "not_resolved"  # no client-ip layer ran in front of the key check
REASON_OUTSIDE = "outside_ranges"
PARSED_RANGE_SETS = 1024  # distinct allowlists kept parsed, so a call never re-parses its key's ranges

log = logging.getLogger(__name__)


def admit(principal: Principal, client: ClientAddress | None) -> None:
    """Raise ``ip_not_allowed`` when ``principal`` is restricted and ``client`` is not inside its ranges."""
    if not principal.allowed_cidrs:
        return
    if client is None or client.address is None:
        reason = client.reason.value if client is not None and client.reason else REASON_NO_CLIENT
        raise _refuse(principal, reason)
    if not contains(_stored(principal.allowed_cidrs), client.address):
        raise _refuse(principal, REASON_OUTSIDE)


@lru_cache(maxsize=PARSED_RANGE_SETS)
def _stored(entries: tuple[str, ...]) -> tuple[IpNetwork, ...]:
    """A range that no longer parses admits no one; the key's other ranges still apply."""
    networks: list[IpNetwork] = []
    for entry in entries:
        try:
            networks.append(parse_network(entry))
        except ValueError:
            log.warning("a stored address range does not parse and admits no client")
    return tuple(networks)


def _refuse(principal: Principal, reason: str) -> AuthError:
    log.info("refused a restricted key's call: %s (key id %s)", reason, principal.kid)
    return AuthError(AuthCode.IP_NOT_ALLOWED)
