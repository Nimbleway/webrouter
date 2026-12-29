"""The key format: ``<plane>_<kid>_<secret>_<crc>``, checked without touching the database.

``plane`` is ``wrk`` for a virtual key (data listener), ``wra`` for an admin key (admin listener) or ``wrm``
for a member credential (the data listener's ``/v1/me/keys`` only).
``kid`` is 12 base32 characters, public and indexed; ``secret`` is 32 random bytes in base32; ``crc``
is 6 base32 characters of a CRC-32 over everything before it, so a typo is refused locally and secret
scanners can match the pattern. Only ``sha256(secret)`` is stored: the secret already carries 256
bits of entropy, so a slow hash would add latency and no safety.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import zlib
from dataclasses import dataclass, field
from enum import StrEnum


class Plane(StrEnum):
    """Which routes a key opens: each plane's keys live in their own table."""

    DATA = "wrk"
    ADMIN = "wra"
    MEMBER = "wrm"


KID_CHARS = 12
SECRET_BYTES = 32
SECRET_CHARS = 52  # 32 bytes in unpadded base32
CRC_CHARS = 6
_CRC_MASK = (1 << (5 * CRC_CHARS)) - 1
_B32 = "abcdefghijklmnopqrstuvwxyz234567"
_PLANES = "|".join(Plane)
_SHAPE = re.compile(
    rf"(?P<plane>{_PLANES})_(?P<kid>[a-z2-7]{{{KID_CHARS}}})_"
    rf"(?P<secret>[a-z2-7]{{{SECRET_CHARS}}})_(?P<crc>[a-z2-7]{{{CRC_CHARS}}})"
)
# Incomplete keys too. The lengths keep names such as ``wrk_integrations_team`` readable.
_MASKED = re.compile(
    rf"(?:((?:{_PLANES})_[a-z2-7]{{{KID_CHARS}}}_)[a-z2-7]{{16,}}|[a-z2-7]{{40,}})(?:_[a-z2-7]{{1,{CRC_CHARS}}})?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParsedKey:
    """A well-formed key. The secret is left out of ``repr`` so a stray log line cannot print it."""

    plane: Plane
    kid: str
    secret: str = field(repr=False)

    @property
    def secret_hash(self) -> str:
        return hash_secret(self.secret)


@dataclass(frozen=True)
class NewKey:
    """A freshly minted key: ``token`` is shown to its owner once, ``secret_hash`` is what gets stored."""

    token: str = field(repr=False)
    plane: Plane
    kid: str
    secret_hash: str


def hash_secret(secret: str) -> str:
    return hashlib.sha256(secret.encode("ascii")).hexdigest()


def same_hash(stored: str | None, presented: str) -> bool:
    """Constant-time comparison; a missing stored hash never matches."""
    return stored is not None and hmac.compare_digest(stored.encode("ascii"), presented.encode("ascii"))


def checksum(body: str) -> str:
    """6 base32 characters of CRC-32 over ``body`` (the key up to its last underscore)."""
    value = zlib.crc32(body.encode("ascii")) & _CRC_MASK
    return "".join(_B32[(value >> shift) & 31] for shift in range(5 * (CRC_CHARS - 1), -1, -5))


def generate(plane: Plane, kid: str | None = None) -> NewKey:
    """A new key; pass the old ``kid`` to rotate a key's secret while keeping its identity."""
    kid = kid or _b32(secrets.token_bytes(8))[:KID_CHARS]
    secret = _b32(secrets.token_bytes(SECRET_BYTES))
    body = f"{plane.value}_{kid}_{secret}"
    return NewKey(token=f"{body}_{checksum(body)}", plane=plane, kid=kid, secret_hash=hash_secret(secret))


def parse(token: str) -> ParsedKey | None:
    """The key's parts, or ``None`` when it is not a key or its checksum is wrong."""
    match = _SHAPE.fullmatch(token)
    if match is None:
        return None
    body, _, crc = token.rpartition("_")
    if not hmac.compare_digest(checksum(body), crc):
        return None
    return ParsedKey(plane=Plane(match["plane"]), kid=match["kid"], secret=match["secret"])


def mask(text: str) -> str:
    """``text`` with ``***`` for each stretch like a key secret; an intact ``<plane>_<kid>_`` before it stays."""
    return _MASKED.sub(r"\1***", text)


def _b32(raw: bytes) -> str:
    return base64.b32encode(raw).decode("ascii").rstrip("=").lower()
