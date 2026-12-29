"""The hops LiteParse's fetch may take, and the caller headers each one gets.

Kept apart from :mod:`web_router.providers.liteparse` so that file stays short.
LiteParse fetches from this machine, so a public URL is a local target
(:mod:`web_router.routing.url_targets`): each hop's name is looked up once and
the request connects to that answer, and every redirect is checked again before
it is requested.
"""

from __future__ import annotations

import httpx

from web_router.constants import PROVIDER_LITEPARSE
from web_router.constants_liteparse import MSG_LITEPARSE_PRIVATE_HOP, MSG_LITEPARSE_PRIVATE_NAME
from web_router.constants_urls import MSG_URL_LOOPBACK, MSG_URL_METADATA, MSG_URL_PRIVATE
from web_router.exceptions import ProviderError
from web_router.routing.url_policy import any_web_url, public_as_written
from web_router.routing.url_targets import Pinned, local_target
from web_router.types_errors import ERROR_KIND_TARGET

_PRIVATE_HOST = frozenset({MSG_URL_LOOPBACK, MSG_URL_METADATA, MSG_URL_PRIVATE})


def pinned(url: str, hop: str, headers: dict[str, str]) -> Pinned:
    """``hop`` as LiteParse requests it: pinned to its checked address, unless ``url`` names a private host.

    Refused when any answer is not public, or the name does not resolve here. Refusing ``url`` itself is no fault
    of the file's, so a chain may still try it; a refused redirect hop is the target's.
    """
    sent = headers_for(headers, url, hop)
    if _asked_private(url):
        return httpx.URL(hop), sent, {}
    target = local_target(hop)
    if target.refused is not None:
        if hop == url:
            raise ProviderError(
                PROVIDER_LITEPARSE, MSG_LITEPARSE_PRIVATE_NAME.format(url=_shown(url), why=target.refused)
            )
        raise _private_hop(url, target.refused)
    return target.pinned(sent)


def next_hop(url: str, hop: str, response: httpx.Response, *, follow: bool) -> str | None:
    """Where a redirect points, or ``None`` when ``response`` is the file; raises for a hop it may not take.

    A public URL may not redirect to a private host: a caller handing in a
    public link never meant this machine to fetch its own network.
    """
    if not (follow and response.is_redirect):
        return None
    # Joined to ``hop``, not ``response.url``: a pinned request's URL names the address, not the host.
    target = str(httpx.URL(hop).join(response.headers["location"]))
    why = any_web_url(target) if _asked_private(url) else public_as_written(target)
    if why is not None:
        raise _private_hop(url, why)
    return target


def headers_for(headers: dict[str, str], url: str, hop: str) -> dict[str, str]:
    """``headers`` while the fetch keeps ``url``'s scheme and host; none once a redirect leaves either."""
    u, h = httpx.URL(url), httpx.URL(hop)
    return headers if (u.scheme, u.netloc) == (h.scheme, h.netloc) else {}


def _asked_private(url: str) -> bool:
    """Whether ``url`` names a private host as written: the one URL LiteParse fetches unpinned, when asked for it."""
    return public_as_written(url) in _PRIVATE_HOST


def _private_hop(url: str, why: str) -> ProviderError:
    return ProviderError(
        PROVIDER_LITEPARSE, MSG_LITEPARSE_PRIVATE_HOP.format(url=_shown(url), why=why), kind=ERROR_KIND_TARGET
    )


def _shown(url: str) -> str:
    """``url`` as a refusal may print it: no userinfo, query or fragment, where a signed link keeps its secret."""
    return str(httpx.URL(url).copy_with(userinfo=b"", query=None, fragment=None))
