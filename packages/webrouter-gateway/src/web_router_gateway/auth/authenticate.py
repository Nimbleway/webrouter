"""Turn an ``Authorization`` header into a :class:`Principal`, or refuse it with a typed :class:`AuthError`.

Each plane has its own authenticator over its own table: the data listener accepts only ``wrk_`` keys, except on
``/v1/me/keys``, which accepts only ``wrm_`` member credentials, and the admin listener only ``wra_`` keys. A
malformed key or a wrong checksum is refused without a database read. The secret is compared in constant time
before the key's state is looked at, so a disabled or expired answer is only ever given to someone who holds
the key.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from web_router_gateway.auth.cache import KeyCache
from web_router_gateway.auth.errors import AuthCode, AuthError
from web_router_gateway.auth.keys import ParsedKey, Plane, parse, same_hash
from web_router_gateway.auth.records import KeyRecord

BEARER = "bearer"

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Principal:
    """Who is calling. A data key names its ``team`` and ``owner``, and in ``issued_by`` the member who made it, if one
    did; an admin key its ``actor`` and ``scopes``; a member credential its ``team`` and, as ``actor``, the member."""

    plane: Plane
    kid: str
    team: str | None
    owner: str | None
    actor: str | None
    scopes: frozenset[str]
    allowed_cidrs: tuple[str, ...] = ()  # empty: any client address; otherwise only these ranges
    issued_by: str | None = None


class Authenticator:
    def __init__(self, plane: Plane, cache: KeyCache, *, now: Callable[[], datetime] | None = None) -> None:
        self.plane = plane
        self._cache = cache
        self._now = now or (lambda: datetime.now(UTC))

    def authenticate(self, authorization: str | None) -> Principal:
        """The caller's principal; raises :class:`AuthError` for anything this listener must refuse.

        May read SQL, so it blocks: call it off the event loop.
        """
        key = self._parse(authorization)
        return self._check(key, self._cache.get(self.plane, key.kid))

    def authenticate_cached(self, authorization: str | None, *, checked: bool = False) -> Principal | None:
        """The same answer when no SQL read is needed (a malformed key, a fresh cache entry); else ``None``.

        ``checked``: the caller has just waited on the version check, so any unexpired entry answers.
        """
        key = self._parse(authorization)
        entry = self._cache.fresh(self.plane, key.kid, checked=checked)
        return None if entry is None else self._check(key, entry.record)

    def version_due(self) -> bool:
        """Whether :meth:`authenticate_cached` waits on the version check, which :meth:`check_version` runs."""
        return self._cache.version_due()

    def check_version(self) -> None:
        """Run the cache's version check if it is due. May read SQL, so it blocks: call it off the event loop."""
        self._cache.check_version()

    def _parse(self, authorization: str | None) -> ParsedKey:
        key = _bearer_key(authorization)
        if key is None or key.plane is not self.plane:
            raise self._refuse(AuthCode.INVALID_KEY, None)
        return key

    def _check(self, key: ParsedKey, record: KeyRecord | None) -> Principal:
        if record is None or record.deleted_at is not None or not self._secret_matches(record, key):
            raise self._refuse(AuthCode.INVALID_KEY, key.kid)
        if record.off_at is not None:
            raise self._refuse(AuthCode.KEY_DISABLED, key.kid)
        if record.expires_at is not None and self._now() >= record.expires_at:
            raise self._refuse(AuthCode.KEY_EXPIRED, key.kid)
        return Principal(
            self.plane,
            record.kid,
            record.team,
            record.owner,
            record.actor,
            record.scopes,
            record.allowed_cidrs,
            record.issued_by,
        )

    def _secret_matches(self, record: KeyRecord, key: ParsedKey) -> bool:
        presented = key.secret_hash
        if same_hash(record.secret_hash, presented):
            return True
        in_grace = record.grace_until is not None and self._now() < record.grace_until
        return in_grace and same_hash(record.previous_hash, presented)

    def _refuse(self, code: AuthCode, kid: str | None) -> AuthError:
        # The kid is public (key listings show it); the secret and the raw header are never logged.
        log.info("refused a %s request: %s (key id %s)", self.plane.value, code.value, kid or "unknown")
        return AuthError(code)


def _bearer_key(authorization: str | None) -> ParsedKey | None:
    if not authorization:
        return None
    scheme, _, token = authorization.strip().partition(" ")
    if scheme.lower() != BEARER:
        return None
    return parse(token.strip())
