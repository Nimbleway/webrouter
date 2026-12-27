"""The metrics scrape token: read-only, valid for ``GET /metrics`` alone, and rotatable without a restart.

The token is not a Gateway key: no table holds it and no other route accepts it, so a leaked scrape token
reads metrics and nothing else, and an admin key in Prometheus' configuration is never needed. The
configuration names up to two references (``telemetry.scrape_tokens``), resolved on every scrape: rotate by
adding the new token, moving Prometheus to it, then removing the old one, or by rewriting a ``file:``
secret in place.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Mapping, Sequence

from web_router_gateway.auth.keys import same_hash
from web_router_gateway.config.refs import resolve
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.observability.constants import TOKEN_READ_TIMEOUT_SECONDS
from web_router_gateway.observability.threads import in_daemon_thread

BEARER = "bearer "
log = logging.getLogger(__name__)


class ScrapeAuth:
    def __init__(self, references: Sequence[str], *, environ: Mapping[str, str] | None = None) -> None:
        self.references = tuple(references)
        self.environ = environ
        self._reading: asyncio.Future[tuple[str, ...]] | None = None
        self._unreadable: set[str] = set()

    @property
    def configured(self) -> bool:
        return bool(self.references)

    async def check(self, authorization: str | None) -> bool | None:
        """Whether ``Authorization: Bearer <token>`` names a configured scrape token, compared in constant time.

        The tokens are read off the event loop, since a ``file:`` reference reads the disk, on a daemon thread
        that never holds up the process's exit. Scrapes that arrive during a read wait on that one read, for at
        most :data:`TOKEN_READ_TIMEOUT_SECONDS`; ``None`` when it takes longer (a stalled secrets mount).
        """
        if self._reading is None or self._reading.done():
            self._reading = in_daemon_thread(self.expected, "scrape-auth")
        try:
            expected = await asyncio.wait_for(asyncio.shield(self._reading), TOKEN_READ_TIMEOUT_SECONDS)
        except TimeoutError:
            return None
        if not authorization or authorization[: len(BEARER)].lower() != BEARER:
            return False
        presented = hash_secret_text(authorization[len(BEARER) :])
        # Every token is compared, so timing does not say which one matched.
        return sum(same_hash(token, presented) for token in expected) > 0

    def expected(self) -> tuple[str, ...]:
        """The hash of each configured token. One that cannot be read (an unset variable, a missing file) is left
        out, so it matches nothing; the others still do."""
        hashes = []
        for reference in self.references:
            try:
                expected = resolve(reference, self.environ).get_secret_value()
            except GatewayConfigError:
                if reference not in self._unreadable:  # once until it reads again, however many scrapes
                    self._unreadable.add(reference)
                    log.warning("scrape token reference %s cannot be read; it matches no bearer", reference)
                continue
            self._unreadable.discard(reference)
            hashes.append(hash_secret_text(expected))
        return tuple(hashes)


def hash_secret_text(text: str) -> str:
    """SHA-256 of any text: a scrape token is the operator's choice, not a Gateway key's base32."""
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()
