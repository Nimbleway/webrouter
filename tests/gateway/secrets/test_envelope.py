"""The envelope opens only with its own key and id, and never as a blob of another kind."""

from __future__ import annotations

import os
from dataclasses import replace

import pytest
from cryptography.exceptions import InvalidTag

from web_router_gateway.secrets.envelope import Envelope, decrypt, encrypt, opens_check, seal_check

MASTER = os.urandom(32)
PLAINTEXT = b"test-vendor-secret"


def _flipped(blob: bytes) -> bytes:
    return blob[:-1] + bytes([blob[-1] ^ 1])


def test_it_opens_with_its_key_and_id() -> None:
    sealed = encrypt(MASTER, "exa-main", PLAINTEXT)

    assert decrypt(MASTER, "exa-main", sealed) == PLAINTEXT
    assert PLAINTEXT not in sealed.wrapped_key + sealed.ciphertext


def test_every_write_uses_a_new_data_key_and_nonces() -> None:
    first, second = (encrypt(MASTER, "exa-main", PLAINTEXT) for _ in range(2))

    with pytest.raises(InvalidTag):
        decrypt(MASTER, "exa-main", Envelope(first.wrapped_key, second.ciphertext))
    assert first.ciphertext[:12] != second.ciphertext[:12]
    assert first.wrapped_key[:12] != second.wrapped_key[:12]


def test_another_key_or_id_does_not_open_it() -> None:
    sealed = encrypt(MASTER, "exa-main", PLAINTEXT)

    for master, credential_id in ((os.urandom(32), "exa-main"), (MASTER, "exa-bulk")):
        with pytest.raises(InvalidTag):
            decrypt(master, credential_id, sealed)


@pytest.mark.parametrize("part", ["wrapped_key", "ciphertext"])
@pytest.mark.parametrize("damage", [_flipped, lambda blob: blob[:5], lambda _blob: b""])
def test_a_damaged_blob_does_not_open(part: str, damage: object) -> None:
    sealed = encrypt(MASTER, "exa-main", PLAINTEXT)
    assert callable(damage)

    with pytest.raises(InvalidTag):
        decrypt(MASTER, "exa-main", replace(sealed, **{part: damage(getattr(sealed, part))}))


def test_the_check_opens_with_its_own_key_only() -> None:
    check = seal_check(MASTER)

    assert opens_check(MASTER, check)
    assert not opens_check(os.urandom(32), check)
    assert not opens_check(MASTER, encrypt(MASTER, "exa-main", PLAINTEXT).wrapped_key)
