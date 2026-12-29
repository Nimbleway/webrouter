"""The keyed digest of a request's inputs, and the digest of its retry key.

A claim stores ``HMAC-SHA256(k, operation || canonical JSON body)`` and the id of ``k``, never the
inputs. ``k`` is derived from a master key, and the digester holds the current one plus every
previous one still needed, so a claim signed before a master-key rotation still verifies after it.
The retry key is stored as a plain SHA-256: it is only a lookup name, scoped to one key and operation.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Sequence
from dataclasses import dataclass, field

from web_router_gateway.requests.errors import ClaimCode, ClaimError

_LABEL = b"webrouter-gateway request digest v1"
_ID_LABEL = b"webrouter-gateway request digest key id v1"
KEY_ID_CHARS = 16
RETRY_KEY_MAX = 255


@dataclass(frozen=True)
class Signature:
    key_id: str
    digest: str = field(repr=False)


class RequestDigester:
    """Signs with the first master key and verifies with any of them."""

    def __init__(self, master_keys: Sequence[bytes]) -> None:
        if not master_keys or any(not key for key in master_keys):
            raise ValueError("a request digester needs at least one non-empty master key")
        derived = [hmac.new(key, _LABEL, hashlib.sha256).digest() for key in master_keys]
        self._keys = {_key_id(key): key for key in reversed(derived)}  # the current key wins a collision
        self._current = _key_id(derived[0])

    def sign(self, operation: str, body: object) -> Signature:
        return Signature(self._current, self._digest(self._keys[self._current], operation, body))

    def matches(self, signature: Signature, operation: str, body: object) -> bool:
        """Whether ``body`` is what ``signature`` signed; raises when the signing key is no longer held."""
        key = self._keys.get(signature.key_id)
        if key is None:
            # Refusing beats guessing: the inputs cannot be compared, so nothing may be dispatched.
            # Waiting will not bring the key back, so the refusal carries no Retry-After.
            raise ClaimError(ClaimCode.STORE_UNAVAILABLE, retryable=False)
        return hmac.compare_digest(self._digest(key, operation, body), signature.digest)

    @staticmethod
    def _digest(key: bytes, operation: str, body: object) -> str:
        message = operation.encode("utf-8") + b"\x00" + canonical(body)
        return hmac.new(key, message, hashlib.sha256).hexdigest()


def canonical(body: object) -> bytes:
    """One byte string per JSON value: sorted keys, no spaces, no NaN. Anything else is a bad request."""
    try:
        text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        return text.encode()  # a lone surrogate fails here, as a ValueError
    except (TypeError, ValueError):
        raise ClaimError(ClaimCode.INVALID_REQUEST) from None


def retry_key_hash(retry_key: str) -> str:
    """The stored name of a client's ``Idempotency-Key``; refuses one that is empty, long or not visible ASCII."""
    if not 0 < len(retry_key) <= RETRY_KEY_MAX or not all("!" <= char <= "~" for char in retry_key):
        raise ClaimError(ClaimCode.INVALID_REQUEST)
    return hashlib.sha256(retry_key.encode("ascii")).hexdigest()


def _key_id(derived: bytes) -> str:
    return hmac.new(derived, _ID_LABEL, hashlib.sha256).hexdigest()[:KEY_ID_CHARS]
