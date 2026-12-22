"""Safe targets for direct requests: a check a caller's URL can pass before anything fetches it.

Experimental. A URL a vendor fetches needs only
:func:`~web_router.routing.url_policy.public_only`. A URL this machine fetches
is looked up once by :func:`local_target`, refused unless every answer is
public, and pinned to that answer by :meth:`Target.pinned`. LiteParse uses it today.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import httpx

from web_router._hosts import host_address
from web_router.constants_urls import (
    MSG_URL_UNPARSEABLE,
    MSG_URL_UNRESOLVED,
    PINNED_CLOSE,
    PINNED_HOST_HEADER,
    PINNED_TLS_NAME,
)
from web_router.routing.url_lookup import answers, answers_refusal
from web_router.routing.url_policy import public_as_written

Pinned = tuple[httpx.URL, dict[str, str], dict[str, Any]]
"""A request as sent to a pinned target: its URL, its headers and its request extensions."""


@dataclass(frozen=True, kw_only=True)
class Target:
    """A URL checked for a local fetch: the host httpx connects to and the address it was checked against.

    ``address`` is ``None`` when the host is a literal address (judged as
    written, nothing to pin) or when the target is refused; ``refused`` says why. ``url`` is left out of the
    repr, since a signed link's query can carry a credential.
    """

    url: str = field(repr=False)
    host: str
    address: str | None = None
    refused: str | None = None

    def pinned(self, headers: Mapping[str, str] | None = None) -> Pinned:
        """The request to send: to :attr:`address`, with the name as ``Host`` and as the TLS server name.

        httpcore verifies the certificate against ``sni_hostname``, so pinning
        keeps TLS checking the name and not the address. ``Connection: close``
        keeps the client from reusing that connection for another name.

        Raises:
            ValueError: for a refused target, which is never to be requested.
        """
        if self.refused is not None:
            raise ValueError(self.refused)
        url, sent = httpx.URL(self.url), {**(headers or {}), **PINNED_CLOSE}
        if self.address is None:
            return url, sent, {}
        host = {PINNED_HOST_HEADER: url.netloc.decode("ascii")}
        return url.copy_with(host=self.address), {**sent, **host}, {PINNED_TLS_NAME: self.host}


def local_target(url: str) -> Target:
    """``url`` checked for this machine to fetch: refused, or pinned to one public answer of a single lookup.

    The URL must pass :func:`~web_router.routing.url_policy.public_as_written`;
    then a name is looked up as httpx will connect to it, and every answer must
    be public. An IPv4 answer is pinned before an IPv6 one.
    """
    if why := public_as_written(url):
        return Target(url=url, host="", refused=why)
    try:
        host = httpx.URL(url).raw_host.decode("ascii")
    except (httpx.InvalidURL, UnicodeError):
        return Target(url=url, host="", refused=MSG_URL_UNPARSEABLE)
    if host_address(host) is not None:
        return Target(url=url, host=host)  # a literal address, judged as written above
    found = answers(host)
    if not found:
        return Target(url=url, host=host, refused=MSG_URL_UNRESOLVED)
    if why := answers_refusal(found):
        return Target(url=url, host=host, refused=why)
    return Target(url=url, host=host, address=next((a for a in found if ":" not in a), found[0]))
