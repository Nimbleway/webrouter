"""Safe targets for direct requests: a check a caller's URL can pass before anything fetches it.

Experimental. A URL handed straight to ``extract``, ``live_data`` or a browser
is fetched in one of two ways, and this module checks each its own way; the
LiteParse backend's local fetch uses it today:

- ``"hosted"``: a vendor fetches it from its own network. The URL is checked as
  it is sent, by :func:`~web_router.routing.url_policy.public_only`. The
  vendor's redirects happen on its network, out of this library's sight, and
  this library never follows them itself.
- ``"local"``: this machine fetches it. :func:`local_target` looks the name up
  once and refuses it unless every answer is public; the request then goes to
  that answer (:meth:`Target.pinned`), the name kept as ``Host`` and as the TLS
  server name, so nothing looks it up again and a second, private answer is
  never connected to. A redirect is a new target: :func:`redirect_target`
  joins it to the hop it came from and checks it the same way -- a fresh
  lookup and a fresh pin -- before it is requested.

A name that does not resolve is admitted for hosted use, where the vendor
resolves it, but refused for a local fetch: there is no answer to pin, and
handing the name on would only look it up again.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

import httpx

from web_router._hosts import host_address
from web_router.constants_urls import (
    MSG_TARGET_KIND,
    MSG_URL_UNPARSEABLE,
    MSG_URL_UNRESOLVED,
    PINNED_HOST_HEADER,
    PINNED_TLS_NAME,
)
from web_router.routing.url_lookup import answers, answers_refusal
from web_router.routing.url_policy import public_as_written, public_only

TargetKind = Literal["hosted", "local"]
"""Who fetches a URL: a vendor from its own network, or this machine."""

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
        keeps TLS checking the name and not the address.

        Raises:
            ValueError: for a refused target, which is never to be requested.
        """
        if self.refused is not None:
            raise ValueError(self.refused)
        url, sent = httpx.URL(self.url), dict(headers or {})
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


def redirect_target(hop: str, location: str) -> Target:
    """Where a redirect from ``hop`` points, checked as a new :func:`local_target`.

    ``hop`` is the URL as asked, not the pinned request's, whose host is the address.
    """
    try:
        joined = str(httpx.URL(hop).join(location))
    except httpx.InvalidURL:
        return Target(url=location, host="", refused=MSG_URL_UNPARSEABLE)
    return local_target(joined)


def target_refusal(url: str, kind: TargetKind) -> str | None:
    """Why ``url`` may not be fetched by ``kind``, or ``None``; a local fetch then requests :func:`local_target`'s pin.

    Raises:
        ValueError: for a ``kind`` that is not one of :data:`TargetKind`.
    """
    if kind == "hosted":
        return public_only(url)
    if kind == "local":
        return local_target(url).refused
    raise ValueError(MSG_TARGET_KIND.format(kind=kind))
