"""Each write has its own data key, and a blob never opens cut short or as another kind."""

from __future__ import annotations

import os

import pytest
from cryptography.exceptions import InvalidTag

from web_router_gateway.secrets.envelope import decrypt, encrypt, opens_check, seal_check

MASTER = os.urandom(32)


def test_every_write_uses_a_new_data_key_and_nonces() -> None:
    (wrapped, ciphertext), (other_wrapped, other_ciphertext) = (encrypt(MASTER, "exa-main", b"x") for _ in range(2))

    with pytest.raises(InvalidTag):
        decrypt(MASTER, "exa-main", wrapped, other_ciphertext)
    assert ciphertext[:12] != other_ciphertext[:12]
    assert wrapped[:12] != other_wrapped[:12]


def test_a_truncated_blob_does_not_open() -> None:
    wrapped, ciphertext = encrypt(MASTER, "exa-main", b"x")

    for damaged in ((wrapped[:5], ciphertext), (wrapped, ciphertext[:5])):
        with pytest.raises(InvalidTag):
            decrypt(MASTER, "exa-main", *damaged)


def test_a_wrapped_data_key_is_not_a_master_key_check() -> None:
    assert opens_check(MASTER, seal_check(MASTER))
    assert not opens_check(MASTER, encrypt(MASTER, "exa-main", b"x")[0])
