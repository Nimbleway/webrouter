"""What leasing a router raises. Each message names the credential, variable or file, never a secret."""

from __future__ import annotations

from web_router_gateway.errors import GatewayConfigError


class CredentialError(GatewayConfigError):
    """A credential set cannot be resolved: a secret is missing, unreadable or names an unknown vendor or value.

    The call fails closed: no router is built and nothing is sent.
    """


class ProfileSecretError(CredentialError):
    """A routing profile's own secret is missing or not usable; the credential set is not at fault.

    ``profile_id`` is for the operator's log alone: the message does not hold it.
    """

    def __init__(self, message: str, profile_id: str) -> None:
        super().__init__(message)
        self.profile_id = profile_id


class PoolFullError(Exception):
    """Every pooled router is leased, so no new one may be built until a call ends."""


class PoolClosedError(Exception):
    """The pool was closed, as the Gateway shuts down: no router is leased from it again."""
