"""What a host name resolves to, judged address by address.

The one DNS lookup :mod:`.url_policy` and :mod:`.url_targets` share: the
policy judges a name by its answers, and a local fetch also connects to one of
them.
"""

from __future__ import annotations

import socket

from web_router._hosts import is_loopback, is_metadata, is_private
from web_router.constants_urls import MSG_URL_LOOPBACK, MSG_URL_METADATA, MSG_URL_PRIVATE


def address_refusal(address: str) -> str | None:
    """Why ``address`` may not be fetched, or ``None`` when it is public."""
    if is_metadata(address):
        return MSG_URL_METADATA
    if is_loopback(address):
        return MSG_URL_LOOPBACK
    if is_private(address):
        return MSG_URL_PRIVATE
    return None


def answers(host: str) -> list[str] | None:
    """The addresses ``host`` resolves to now, in the resolver's order; ``None`` when it does not resolve here."""
    try:
        found = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    except (OSError, UnicodeError):
        return None
    return list(dict.fromkeys(str(answer[4][0]).split("%", 1)[0].lower() for answer in found))


def answers_refusal(addresses: list[str]) -> str | None:
    """Why any of ``addresses`` may not be fetched, or ``None`` when every one is public."""
    for address in addresses:
        if why := address_refusal(address):
            return why
    return None
