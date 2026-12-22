"""An entry as the bytes a built-in store keeps, and back: compressed JSON, read through the typed entries.

An entry that cannot be read -- a newer envelope, a payload a newer release wrote, a damaged row -- is a miss,
logged, never an error: the call then goes live, as it would with no cache at all.
"""

from __future__ import annotations

import json
import logging
import math
import zlib
from typing import Any

from pydantic import ValidationError

from web_router.constants_cache import (
    CACHE_ENTRY_VERSION,
    CACHE_LOGGER,
    CACHE_MAX_EXPANDED_BYTES,
    CACHE_UNREADABLE_SIZE,
    CACHE_UNREADABLE_VERSION,
    MSG_CACHE_BAD_LIMIT,
    MSG_CACHE_BAD_TTL,
    MSG_CACHE_UNREADABLE,
)
from web_router.exceptions import ConfigurationError
from web_router.exceptions_cache import CacheEntryTooLargeError
from web_router.types_cache import CacheEntry, entry_from

logger = logging.getLogger(CACHE_LOGGER)


def encode(entry: CacheEntry[Any], max_entry_bytes: int) -> bytes:
    """``entry`` compressed, or :class:`CacheEntryTooLargeError` when it is over ``max_entry_bytes``, or over
    :data:`CACHE_MAX_EXPANDED_BYTES` uncompressed, which :func:`decode` would refuse."""
    expanded = entry.model_dump_json().encode()
    if len(expanded) > CACHE_MAX_EXPANDED_BYTES:
        raise CacheEntryTooLargeError(len(expanded), CACHE_MAX_EXPANDED_BYTES)
    blob = zlib.compress(expanded)
    if len(blob) > max_entry_bytes:
        raise CacheEntryTooLargeError(len(blob), max_entry_bytes)
    return blob


def decode(blob: bytes) -> CacheEntry[Any] | None:
    """The entry ``blob`` holds, or ``None`` when it cannot be read as one of this envelope's version."""
    try:
        stream = zlib.decompressobj()
        expanded = stream.decompress(blob, CACHE_MAX_EXPANDED_BYTES + 1)
        if not stream.eof:  # past the limit, or cut short
            return _unreadable(CACHE_UNREADABLE_SIZE)
        data = json.loads(expanded)
    # TypeError: a client that hands back text, not bytes. RecursionError: JSON nested too deep to parse.
    except (zlib.error, ValueError, TypeError, RecursionError) as exc:
        return _unreadable(type(exc).__name__)
    if not isinstance(data, dict) or data.get("version") != CACHE_ENTRY_VERSION:
        return _unreadable(CACHE_UNREADABLE_VERSION)
    try:
        return entry_from(data)
    except (ValidationError, TypeError) as exc:  # TypeError: a tool that is not a string, say
        return _unreadable(type(exc).__name__)


def decode_many(blobs: list[bytes | None]) -> list[CacheEntry[Any] | None]:
    """Each blob's entry, in order; ``None`` for one that is missing or cannot be read."""
    return [None if blob is None else decode(blob) for blob in blobs]


def _unreadable(why: str) -> CacheEntry[Any] | None:
    # The reason only: an entry's contents are a caller's query or page and stay out of the log.
    logger.warning(MSG_CACHE_UNREADABLE, why)
    return None


def positive_bytes(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ConfigurationError(MSG_CACHE_BAD_LIMIT.format(name=name, value=value))
    return value


def checked_ttl(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 < value < math.inf:
        raise ValueError(MSG_CACHE_BAD_TTL.format(value=value))
    return float(value)
