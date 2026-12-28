"""The key specs of the three built-in tools: which of a call's params its key holds, and in what form.

Every field a spec keys is always in the document, ``None`` when the call left it unset, so adding a param to
the call cannot shift another's meaning. A param the spec neither keys nor knows to leave out makes the call
uncacheable rather than ignored: a new param that changes the response must never be served another call's.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Collection, Mapping
from ipaddress import IPv6Address
from typing import Any, cast

from web_router.constants_cache import (
    ANSWER_KEYED,
    ANSWER_UNKEYED,
    CACHE_BYPASS_DATA_APIS_ONLY,
    CACHE_BYPASS_PROFILE,
    CACHE_BYPASS_PROVIDER_OPTIONS,
    CACHE_BYPASS_UNKEYED,
    CACHE_DEFAULT_SEARCH_INDEX,
    CACHE_URL_EDGE,
    CACHE_URL_MAX_PORT,
    CACHE_URL_PARTS,
    CACHE_URL_REMOVED,
    CACHE_URL_ROUTE,
    CACHE_URL_SCHEMES,
    CACHE_WHITESPACE,
    EXTRACT_KEYED,
    EXTRACT_UNKEYED,
    MSG_CACHE_EXTRACT_FORMAT,
    MSG_CACHE_KEY_VALUE,
    MSG_CACHE_QUERY,
    MSG_CACHE_URL,
    SEARCH_KEYED,
    SEARCH_UNKEYED,
)
from web_router.exceptions_cache import UncacheableCallError
from web_router.types_vendor import VendorNames, vendor_names


def search_key_params(params: Mapping[str, Any]) -> dict[str, Any]:
    """A search's key fields: the query normalized, its filters sorted, the index defaulted to ``general``."""
    if params.get("data_apis_only"):
        raise UncacheableCallError(CACHE_BYPASS_DATA_APIS_ONLY)
    _refuse_unkeyed(params, SEARCH_KEYED, SEARCH_UNKEYED)
    return {
        **_question(params),
        "search_depth": _text(params, "search_depth"),
        "index": _text(params, "index") or CACHE_DEFAULT_SEARCH_INDEX,
        "effort": _text(params, "effort"),
    }


def answer_key_params(params: Mapping[str, Any]) -> dict[str, Any]:
    """An answer's key fields: a search's, less the depth, index and effort an answer does not take."""
    _refuse_unkeyed(params, ANSWER_KEYED, ANSWER_UNKEYED)
    return _question(params)


def _question(params: Mapping[str, Any]) -> dict[str, Any]:
    """The fields a search and an answer share: the query and the filters on its sources."""
    return {
        "query": normalized_query(params.get("query")),
        "include_domains": _domains(params, "include_domains"),
        "exclude_domains": _domains(params, "exclude_domains"),
        "recency": _text(params, "recency"),
        "country": _cased(params, "country", upper=True),
        "locale": _cased(params, "locale", upper=False),
        "safe_search": _text(params, "safe_search"),
        "mode": _text(params, "mode"),
    }


def extract_key_params(params: Mapping[str, Any]) -> dict[str, Any]:
    """One page's key fields: its URL normalized and the format it is returned in."""
    if params.get("profile"):
        raise UncacheableCallError(CACHE_BYPASS_PROFILE)
    _refuse_unkeyed(params, EXTRACT_KEYED, EXTRACT_UNKEYED)
    if not _text(params, "format"):
        raise ValueError(MSG_CACHE_EXTRACT_FORMAT)
    return {"url": normalized_url(params.get("url")), "format": params["format"], "mode": _text(params, "mode")}


def normalized_query(query: object) -> str:
    """``query`` in NFKC, lowercased by Unicode's full case mapping, split on Unicode white space and joined by one
    space."""
    if not isinstance(query, str):
        raise ValueError(MSG_CACHE_QUERY)
    words = CACHE_WHITESPACE.split(unicodedata.normalize("NFKC", query).lower())
    normalized = " ".join(word for word in words if word)
    if not normalized:
        raise ValueError(MSG_CACHE_QUERY)
    return normalized


def normalized_url(url: object) -> str:
    """``url`` cleaned as a browser's address bar would, its scheme and host lowercased, a default port, an empty
    query and a fragment dropped, and ``/`` for no path. A fragment that is a route (``#/pricing``) is kept, since it
    names another page.

    Nothing else changes: no percent-encoding, dot segments or international host names are rewritten, so the
    path and query are sent as they were. Only http and https URLs are keyed.
    """
    if not isinstance(url, str):
        raise ValueError(MSG_CACHE_URL)
    parts = CACHE_URL_PARTS.fullmatch(CACHE_URL_REMOVED.sub("", url).strip(CACHE_URL_EDGE))
    scheme = parts["scheme"].lower() if parts else ""
    if parts is None or scheme not in CACHE_URL_SCHEMES:
        raise ValueError(MSG_CACHE_URL)
    userinfo = f"{parts['userinfo']}@" if parts["userinfo"] else ""
    query = f"?{parts['query']}" if parts["query"] else ""
    route = (parts["fragment"] or "").startswith(CACHE_URL_ROUTE)
    fragment = f"#{parts['fragment']}" if route else ""
    host = _host(parts["host"]) + _port(parts["port"], CACHE_URL_SCHEMES[scheme])
    return f"{scheme}://{userinfo}{host}{parts['path'] or '/'}{query}{fragment}"


def _host(sent: str) -> str:
    """``sent`` lowercased, a name with no trailing dot; brackets hold an IPv6 address, whose zone keeps its case."""
    if not sent.startswith("["):
        host = sent.lower().rstrip(".")
        if not host:
            raise ValueError(MSG_CACHE_URL)
        return host
    address, percent, zone = sent[1:-1].partition("%")
    try:
        IPv6Address(f"{address}{percent}{zone}")
    except ValueError:
        raise ValueError(MSG_CACHE_URL) from None  # its own message shows the host
    return f"[{address.lower()}{percent}{zone}]"


def _port(sent: str | None, default: int) -> str:
    """``:port`` as a plain decimal, or nothing for none and for the scheme's ``default``."""
    digits = (sent or "").lstrip("0")
    if not sent or digits == str(default):
        return ""
    if len(digits) > len(str(CACHE_URL_MAX_PORT)) or int(digits or 0) > CACHE_URL_MAX_PORT:
        raise ValueError(MSG_CACHE_URL)
    return f":{digits or 0}"


def _refuse_unkeyed(params: Mapping[str, Any], keyed: Collection[str], unkeyed: Collection[str]) -> None:
    newer = VendorNames.__annotations__
    names = cast("VendorNames[Any]", {name: value for name, value in params.items() if name in newer})
    _, options = vendor_names(params.get("provider"), params.get("provider_options"), names)
    if options:
        raise UncacheableCallError(CACHE_BYPASS_PROVIDER_OPTIONS)
    for name, value in params.items():
        if value is not None and name not in keyed and name not in unkeyed and name not in newer:
            raise UncacheableCallError(CACHE_BYPASS_UNKEYED, param=name)


def _text(params: Mapping[str, Any], name: str) -> str | None:
    value = params.get(name)
    if value is None or isinstance(value, str):
        return value
    raise ValueError(MSG_CACHE_KEY_VALUE.format(name=name, kind="text", got=type(value).__name__))


def _domains(params: Mapping[str, Any], name: str) -> list[str] | None:
    value = params.get(name)
    listed = [value] if isinstance(value, str) else value
    if listed is None:
        return None
    if not isinstance(listed, list | tuple):
        raise ValueError(MSG_CACHE_KEY_VALUE.format(name=name, kind="a list of text", got=type(value).__name__))
    for domain in listed:
        if not isinstance(domain, str):
            raise ValueError(MSG_CACHE_KEY_VALUE.format(name=name, kind="a list of text", got=type(domain).__name__))
    # Sorted by code point, as Python sorts text; JavaScript's default sort compares UTF-16 units instead.
    cleaned = {domain.strip(CACHE_URL_EDGE).lower().rstrip(".") for domain in listed}
    return sorted(domain for domain in cleaned if domain) or None


def _cased(params: Mapping[str, Any], name: str, *, upper: bool) -> str | None:
    value = _text(params, name)
    if value is None:
        return None
    text = value.strip(CACHE_URL_EDGE)
    return text.upper() if upper else text.lower()
