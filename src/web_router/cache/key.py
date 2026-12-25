""":func:`cache_key`: the address a call's response is stored under, and the registry of tools that have one.

A key is the SHA-256 of a canonical JSON document holding the tool, the call's params as the tool's spec
normalizes them, the caller's scope and :data:`CACHE_KEY_VERSION`, so no raw query text or URL appears in it.
The spec, with test vectors any language can check itself against, is https://docs.webrouter.net/cache-key-spec;
this module and :mod:`web_router.cache.key_specs` are its reference implementation.

``search``, ``extract`` and ``answer`` are registered here; research and browse are never cached. Another
service registers its own tool -- ``serp.google``, say -- with :func:`register_cache_tool`, and keys it through
the same function.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Mapping
from typing import Any

from web_router.cache.key_specs import answer_key_params, extract_key_params, search_key_params
from web_router.constants_cache import (
    CACHE_BYPASS_TOOL,
    CACHE_KEY_VERSION,
    CACHE_TOOL_NAME,
    MSG_CACHE_KEY_DOCUMENT,
    MSG_CACHE_SCOPE,
    MSG_CACHE_TOOL_NAME,
    MSG_CACHE_TOOL_RESERVED,
    MSG_CACHE_TOOL_TAKEN,
)
from web_router.exceptions import ConfigurationError
from web_router.exceptions_cache import UncacheableCallError
from web_router.types_cache import KNOWN_TOOLS

KeyParams = Callable[[Mapping[str, Any]], dict[str, Any]]
"""A tool's key spec: the call's params in, the fields its key holds out.

It raises :class:`~web_router.exceptions_cache.UncacheableCallError` for a call that must not be cached, and
``ValueError`` for one it cannot key. It returns a dict of text, whole numbers, booleans, ``None`` and lists of
text; anything else is refused, since languages write other values differently.
"""

_BUILT_IN: dict[str, KeyParams] = {
    "search": search_key_params,
    "extract": extract_key_params,
    "answer": answer_key_params,
}
_registered: dict[str, KeyParams] = dict(_BUILT_IN)
_lock = threading.Lock()


def register_cache_tool(tool: str, key_params: KeyParams, *, replace: bool = False) -> None:
    """Make ``tool`` cacheable, keyed by ``key_params``.

    ``tool`` is lowercase, dotted by service (``serp.google``). A name already registered raises unless
    ``replace`` is set; ``search``, ``extract`` and ``answer`` can never be replaced: every service shares their keys.
    ``pointer`` is refused too: the cache keeps its own entries under it.
    """
    if not CACHE_TOOL_NAME.fullmatch(tool):
        raise ConfigurationError(MSG_CACHE_TOOL_NAME.format(tool=tool))
    if tool not in _BUILT_IN and tool in KNOWN_TOOLS:  # the cache reads its entries as its own type, never the tool's
        raise ConfigurationError(MSG_CACHE_TOOL_RESERVED.format(tool=tool))
    with _lock:
        if tool in _BUILT_IN or (tool in _registered and not replace):
            raise ConfigurationError(MSG_CACHE_TOOL_TAKEN.format(tool=tool))
        _registered[tool] = key_params


def unregister_cache_tool(tool: str) -> None:
    """Forget a tool :func:`register_cache_tool` added; a built-in one, or one never added, is left alone."""
    with _lock:
        if tool not in _BUILT_IN:
            _registered.pop(tool, None)


def cache_tools() -> frozenset[str]:
    """Every tool that has a key spec now."""
    with _lock:
        return frozenset(_registered)


def key_document(tool: str, params: Mapping[str, Any], *, scope: str | None = None) -> str:
    """The canonical JSON :func:`cache_key` hashes: what to compare when another language's key differs."""
    if scope is not None and (not isinstance(scope, str) or not scope):
        got = "empty text" if scope == "" else f"a value of type {type(scope).__name__}"
        raise ValueError(MSG_CACHE_SCOPE.format(got=got))
    with _lock:
        key_params = _registered.get(tool)
    if key_params is None:
        raise UncacheableCallError(CACHE_BYPASS_TOOL)
    fields = key_params(params)
    _check_fields(fields)
    document = {"tool": tool, "params": fields, "scope": scope, "version": CACHE_KEY_VERSION}
    text = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    text.encode()  # a lone surrogate has no UTF-8 form: UnicodeEncodeError, a ValueError, rather than a key
    return text


def _check_fields(fields: object) -> None:
    """Hold what a spec returns to the values every language writes alike; a float or a nested object is refused."""
    if not isinstance(fields, dict) or not all(isinstance(name, str) for name in fields):
        raise ValueError(MSG_CACHE_KEY_DOCUMENT.format(name="params", got=type(fields).__name__))
    for name, value in fields.items():
        plain = (
            value is None or isinstance(value, str | bool) or (isinstance(value, int) and not isinstance(value, bool))
        )
        listed = isinstance(value, list) and all(isinstance(item, str) for item in value)
        if not (plain or listed):
            raise ValueError(MSG_CACHE_KEY_DOCUMENT.format(name=name, got=type(value).__name__))


def cache_key(tool: str, params: Mapping[str, Any], *, scope: str | None = None) -> str:
    """The key a ``tool`` call with ``params`` is stored under: 64 lowercase hex digits.

    ``params`` are the call's params by name, as the tool's spec reads them. ``scope`` is the caller's: a team,
    an agent, an account, or None for none. It is hashed as given, so two scopes never share a key.

    ``vendor`` and ``vendor_options`` are read as ``provider`` and ``provider_options``, and both names of one
    raise ``TypeError``, as on a call. ``provider`` is left out of a search's, an answer's and an extract's key
    without being read, so resolve an id that pins a vendor mode first: key ``exa:exa-instant`` by passing
    ``mode="exa-instant"``.

    Raises
    :class:`~web_router.exceptions_cache.UncacheableCallError`, with its ``reason``, for a tool with no spec
    or a call its spec will not cache, and ``ValueError`` for one it cannot key: a blank query, a URL that is
    not http or https, an extract with no format, an empty scope, or a value of the wrong type.
    """
    return hashlib.sha256(key_document(tool, params, scope=scope).encode()).hexdigest()
