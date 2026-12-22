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
from functools import partial

from web_router_gateway.auth.keys import same_hash
from web_router_gateway.config.refs import resolve
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.observability.threads import in_daemon_thread

BEARER = "bearer "
log = logging.getLogger(__name__)


class ScrapeAuth:
    def __init__(self, references: Sequence[str], *, environ: Mapping[str, str] | None = None) -> None:
        self.references = tuple(references)
        self.environ = environ
        self._reading: asyncio.Future[bool] | None = None
        self._unreadable: set[str] = set()

    @property
    def configured(self) -> bool:
        return bool(self.references)

    async def check(self, authorization: str | None) -> bool:
        """:meth:`allows`, run off the event loop, since a ``file:`` reference reads the disk.

        One read at a time: while one is in flight, say on a stalled secrets mount, the next is refused at once
        instead of queuing, and the read's daemon thread never holds up the process's exit.
        """
        if self._reading is not None and not self._reading.done():
            return False
        self._reading = in_daemon_thread(partial(self.allows, authorization), "scrape-auth")
        return await asyncio.shield(self._reading)

    def allows(self, authorization: str | None) -> bool:
        """Whether ``Authorization: Bearer <token>`` names a configured scrape token, compared in constant time.

        A reference that cannot be read (an unset variable, a missing file) matches nothing; the others still do.
        """
        if not authorization or authorization[: len(BEARER)].lower() != BEARER:
            return False
        presented = hash_secret_text(authorization[len(BEARER) :])
        matched = False
        for reference in self.references:
            try:
                expected = resolve(reference, self.environ).get_secret_value()
            except GatewayConfigError:
                if reference not in self._unreadable:  # once until it reads again, however many scrapes
                    self._unreadable.add(reference)
                    log.warning("scrape token reference %s cannot be read; it matches no bearer", reference)
                continue
            self._unreadable.discard(reference)
            # Every reference is compared, so timing does not say which one matched.
            matched = same_hash(hash_secret_text(expected), presented) or matched
        return matched


def hash_secret_text(text: str) -> str:
    """SHA-256 of any text: a scrape token is the operator's choice, not a Gateway key's base32."""
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()
