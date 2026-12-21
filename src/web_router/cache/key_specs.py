"""The key specs of the two built-in methods: which of a call's parameters its key holds, and in what form.

Every field a spec keys is always in the document, ``None`` when the call left it unset, so adding a parameter
to the call cannot shift another's meaning. A parameter the spec neither keys nor knows to leave out makes the
call uncacheable rather than ignored: a new option that changes the answer must never be served another call's.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Collection, Mapping
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from web_router.constants_cache import (
    CACHE_BYPASS_DATA_APIS_ONLY,
    CACHE_BYPASS_PROFILE,
    CACHE_BYPASS_PROVIDER_OPTIONS,
    CACHE_BYPASS_UNKEYED,
    CACHE_DEFAULT_PORTS,
    CACHE_DEFAULT_SEARCH_INDEX,
    EXTRACT_KEYED,
    EXTRACT_UNKEYED,
    MSG_CACHE_EXTRACT_FORMAT,
    MSG_CACHE_QUERY,
    MSG_CACHE_URL,
    SEARCH_KEYED,
    SEARCH_UNKEYED,
)
from web_router.exceptions_cache import UncacheableCallError


def search_key_params(params: Mapping[str, Any]) -> dict[str, Any]:
    """A search's key fields: the query normalized, its filters sorted, the index defaulted to ``general``."""
    if params.get("data_apis_only"):
        raise UncacheableCallError(CACHE_BYPASS_DATA_APIS_ONLY)
    _refuse_unkeyed(params, SEARCH_KEYED, SEARCH_UNKEYED)
    return {
        "query": normalized_query(params.get("query")),
        "search_depth": params.get("search_depth"),
        "index": params.get("index") or CACHE_DEFAULT_SEARCH_INDEX,
        "include_domains": _domains(params.get("include_domains")),
        "exclude_domains": _domains(params.get("exclude_domains")),
        "recency": params.get("recency"),
        "country": _cased(params.get("country"), upper=True),
        "locale": _cased(params.get("locale"), upper=False),
        "safe_search": params.get("safe_search"),
        "effort": params.get("effort"),
        "mode": params.get("mode"),
    }


def extract_key_params(params: Mapping[str, Any]) -> dict[str, Any]:
    """One page's key fields: its URL normalized and the format it was, or would be, returned in."""
    if params.get("profile"):
        raise UncacheableCallError(CACHE_BYPASS_PROFILE)
    _refuse_unkeyed(params, EXTRACT_KEYED, EXTRACT_UNKEYED)
    if not params.get("format"):
        raise ValueError(MSG_CACHE_EXTRACT_FORMAT)
    return {"url": normalized_url(params.get("url")), "format": params["format"], "mode": params.get("mode")}


def normalized_query(query: object) -> str:
    """``query`` in NFKC, lowercased, with each run of whitespace one space and none at either end."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError(MSG_CACHE_QUERY)
    return " ".join(unicodedata.normalize("NFKC", query).lower().split())


def normalized_url(url: object) -> str:
    """``url`` with its scheme and host lowercased, a default port and the fragment dropped, and ``/`` for no path.

    The path and query are kept as sent: a site may tell their case or order apart.
    """
    if not isinstance(url, str) or not url.strip():
        raise ValueError(MSG_CACHE_URL)
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").rstrip(".")
    if ":" in host:
        host = f"[{host}]"
    if parts.port is not None and CACHE_DEFAULT_PORTS.get(scheme) != parts.port:
        host = f"{host}:{parts.port}"
    userinfo = parts.netloc.rpartition("@")[0]
    netloc = f"{userinfo}@{host}" if userinfo else host
    return urlunsplit((scheme, netloc, parts.path or "/", parts.query, ""))


def _refuse_unkeyed(params: Mapping[str, Any], keyed: Collection[str], unkeyed: Collection[str]) -> None:
    if params.get("provider_options"):
        raise UncacheableCallError(CACHE_BYPASS_PROVIDER_OPTIONS)
    for name, value in params.items():
        if value is not None and name not in keyed and name not in unkeyed:
            raise UncacheableCallError(CACHE_BYPASS_UNKEYED, parameter=name)


def _domains(domains: Any) -> list[str] | None:
    if not domains:
        return None
    listed = [domains] if isinstance(domains, str) else list(domains)
    cleaned = {str(domain).strip().lower().rstrip(".") for domain in listed}
    return sorted(domain for domain in cleaned if domain) or None


def _cased(value: object, *, upper: bool) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text.upper() if upper else text.lower()
