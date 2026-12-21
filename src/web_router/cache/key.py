""":func:`cache_key`: the address a call's answer is stored under, and the registry of methods that have one.

A key is the SHA-256 of a canonical JSON document holding the method, :data:`CACHE_KEY_VERSION` and the call's
parameters as the method's spec normalizes them, so no raw query text or URL appears in it. The spec, with test
vectors any language can check itself against, is https://docs.webrouter.net/cache-key-spec; this module and
:mod:`web_router.cache.key_specs` are its reference implementation.

``search`` and ``extract`` are registered here. Another service registers its own method -- ``serp.google``,
say -- with :func:`register_cache_method`, and keys it through the same function.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Mapping
from typing import Any

from web_router.cache.key_specs import extract_key_params, search_key_params
from web_router.constants_cache import (
    CACHE_BYPASS_METHOD,
    CACHE_KEY_VERSION,
    CACHE_METHOD_NAME,
    MSG_CACHE_KEY_DOCUMENT,
    MSG_CACHE_METHOD_NAME,
    MSG_CACHE_METHOD_TAKEN,
)
from web_router.exceptions import ConfigurationError
from web_router.exceptions_cache import UncacheableCallError

KeyParams = Callable[[Mapping[str, Any]], dict[str, Any]]
"""A method's key spec: the call's parameters in, the fields its key holds out.

It raises :class:`~web_router.exceptions_cache.UncacheableCallError` for a call that must not be cached, and
``ValueError`` for one it cannot key. It returns a dict of text, whole numbers, booleans, ``None`` and lists of
text; anything else is refused, since languages write other values differently.
"""

_BUILT_IN: dict[str, KeyParams] = {"search": search_key_params, "extract": extract_key_params}
_registered: dict[str, KeyParams] = dict(_BUILT_IN)
_lock = threading.Lock()


def register_cache_method(method: str, key_params: KeyParams, *, replace: bool = False) -> None:
    """Make ``method`` cacheable, keyed by ``key_params``.

    ``method`` is lowercase, dotted by service (``serp.google``). A name already registered raises unless
    ``replace`` is set; ``search`` and ``extract`` can never be replaced, since every service shares their keys.
    """
    if not CACHE_METHOD_NAME.fullmatch(method):
        raise ConfigurationError(MSG_CACHE_METHOD_NAME.format(method=method))
    with _lock:
        if method in _BUILT_IN or (method in _registered and not replace):
            raise ConfigurationError(MSG_CACHE_METHOD_TAKEN.format(method=method))
        _registered[method] = key_params


def unregister_cache_method(method: str) -> None:
    """Forget a method :func:`register_cache_method` added; a built-in one, or one never added, is left alone."""
    with _lock:
        if method not in _BUILT_IN:
            _registered.pop(method, None)


def cache_methods() -> frozenset[str]:
    """Every method that has a key spec now."""
    with _lock:
        return frozenset(_registered)


def key_document(method: str, params: Mapping[str, Any]) -> str:
    """The canonical JSON :func:`cache_key` hashes: what to compare when another language's key differs."""
    with _lock:
        key_params = _registered.get(method)
    if key_params is None:
        raise UncacheableCallError(CACHE_BYPASS_METHOD)
    fields = key_params(params)
    _check_fields(fields)
    document = {"method": method, "params": fields, "version": CACHE_KEY_VERSION}
    text = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    text.encode()  # a lone surrogate has no UTF-8 form: UnicodeEncodeError, a ValueError, rather than a key
    return text


def _check_fields(fields: object) -> None:
    """Hold a spec's answer to the values every language writes alike; a float or a nested object is refused."""
    if not isinstance(fields, dict) or not all(isinstance(name, str) for name in fields):
        raise ValueError(MSG_CACHE_KEY_DOCUMENT.format(name="params", value=fields))
    for name, value in fields.items():
        plain = (
            value is None or isinstance(value, str | bool) or (isinstance(value, int) and not isinstance(value, bool))
        )
        listed = isinstance(value, list) and all(isinstance(item, str) for item in value)
        if not (plain or listed):
            raise ValueError(MSG_CACHE_KEY_DOCUMENT.format(name=name, value=value))


def cache_key(method: str, params: Mapping[str, Any]) -> str:
    """The key a ``method`` call with ``params`` is stored under: 64 lowercase hex digits.

    ``params`` are the call's arguments by name, as the method's spec reads them. Raises
    :class:`~web_router.exceptions_cache.UncacheableCallError`, with its ``reason``, for a method with no spec
    or a call its spec will not cache, and ``ValueError`` for one it cannot key: a blank query, a URL that is
    not http or https, an extract with no format, or a value of the wrong type.
    """
    return hashlib.sha256(key_document(method, params).encode()).hexdigest()
