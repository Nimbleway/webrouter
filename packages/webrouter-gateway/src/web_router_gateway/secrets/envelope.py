"""Envelope encryption: AES-256-GCM under a fresh data key per write, itself wrapped by the master key.

Both layers authenticate the credential's id, so a row copied onto another id does not open. A sealed
blob is its random 96-bit nonce followed by the ciphertext and tag.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from web_router_gateway.secrets.constants import KEY_BYTES

NONCE_BYTES = 12

# What a blob is for, authenticated with it: a blob of one kind never opens as another.
_CHECK = b"master-key-check"
_DATA_KEY = b"data-key:"
_CREDENTIAL = b"credential:"


@dataclass(frozen=True)
class Envelope:
    wrapped_key: bytes
    ciphertext: bytes


def seal_check(master: bytes) -> bytes:
    """A blob only ``master`` opens, stored so a later start can tell whether it holds the same key."""
    return _seal(master, b"", _CHECK)


def opens_check(master: bytes, sealed: bytes) -> bool:
    try:
        _open(master, sealed, _CHECK)
    except InvalidTag:
        return False
    return True


def encrypt(master: bytes, credential_id: str, plaintext: bytes) -> Envelope:
    data_key, bound = os.urandom(KEY_BYTES), credential_id.encode()
    return Envelope(_seal(master, data_key, _DATA_KEY + bound), _seal(data_key, plaintext, _CREDENTIAL + bound))


def decrypt(master: bytes, credential_id: str, envelope: Envelope) -> bytes:
    """The plaintext, or :class:`InvalidTag` for another key, another id or a changed byte."""
    bound = credential_id.encode()
    data_key = _open(master, envelope.wrapped_key, _DATA_KEY + bound)
    return _open(data_key, envelope.ciphertext, _CREDENTIAL + bound)


def _seal(key: bytes, plaintext: bytes, associated: bytes) -> bytes:
    nonce = os.urandom(NONCE_BYTES)
    return nonce + AESGCM(key).encrypt(nonce, plaintext, associated)


def _open(key: bytes, sealed: bytes, associated: bytes) -> bytes:
    if len(sealed) <= NONCE_BYTES:  # cut short: the library would refuse the nonce with an error of its own
        raise InvalidTag
    return AESGCM(key).decrypt(sealed[:NONCE_BYTES], sealed[NONCE_BYTES:], associated)
