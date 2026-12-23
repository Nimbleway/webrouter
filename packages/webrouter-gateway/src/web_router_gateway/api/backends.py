"""Backends a REST call never reaches: those that fetch from the Gateway's own host.

The pooled router already refuses a named backend the credential set does not hold, unless gateway.yaml says
``keyless: true``, and leaves the keyless tiers out of ``auto``. Neither covers a backend that reads a page from
this host, which keyless admits and extract's ``auto`` may reach through a document parser. :class:`ServedGrant`
refuses those in its ``admit`` hook, before ranking and before every attempt, and a call naming one is refused
with 422 ``no_backend_configured`` before anything is priced.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass

from web_router_gateway.api import constants as c
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.auth import Principal
from web_router_gateway.execution import Grant, Grants
from web_router_gateway.execution.grants import backend


@dataclass(frozen=True)
class ServedGrant(Grant):
    """A grant that never reaches a backend in ``refused``, however the call spells it."""

    refused: frozenset[str] = c.LOCAL_FETCH_BACKENDS

    def allows(self, method: str, provider: str) -> bool:
        return backend(provider) not in self.refused and super().allows(method, provider)

    def check(self, method: str, provider: str) -> None:
        """The grant's own check first (403), then 422 for a named backend this Gateway never runs."""
        Grant.check(dataclasses.replace(self, refused=frozenset()), method, provider)
        if backend(provider) in self.refused:
            raise ApiError(ApiCode.NO_BACKEND_CONFIGURED, c.MSG_NO_BACKEND)


def serving(grants: Grants) -> Callable[[Principal], ServedGrant]:
    """``grants`` narrowed by :class:`ServedGrant`: never a backend that fetches from this host."""

    def grant(principal: Principal) -> ServedGrant:
        base = grants(principal)
        return ServedGrant(**{field.name: getattr(base, field.name) for field in dataclasses.fields(Grant)})

    return grant
