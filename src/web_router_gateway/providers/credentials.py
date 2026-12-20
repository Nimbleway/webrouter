"""Turn one credential set into the values one router needs, read from the references gateway.yaml registers.

Only a reference an operator wrote under ``credentials:`` is ever read: the process environment is never scanned,
and a router built from a :class:`ResolvedSet` reads nothing else. A secret that is missing, empty or unreadable
fails the whole set closed. Every secret is read again on each resolve, so a rotated file or variable is picked up
by the next call, and :attr:`ResolvedSet.fingerprint` says whether anything changed.
"""

from __future__ import annotations

import hashlib
import hmac
import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from web_router.registry_answer import every_provider_name
from web_router.vendors.catalog import builtin_catalog
from web_router_gateway.config.refs import resolve
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.config.schema_access import Credential
from web_router_gateway.constants_providers import (
    MSG_SECRET_MISSING,
    MSG_UNKNOWN_SET,
    MSG_UNKNOWN_VALUE,
    MSG_UNKNOWN_VENDOR,
    MSG_VENDOR_TWICE,
    PROFILE_AUTO,
)
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.providers.errors import CredentialError

Values = dict[str, dict[str, str]]
"""``{vendor: {name: secret}}``: what a router takes as ``provider_config`` or ``data_api_credentials``."""


@dataclass(frozen=True)
class ResolvedSet:
    """One credential set as read just now. Its secrets never appear in its ``repr``."""

    set_id: str
    fingerprint: str
    """Changes exactly when a secret does; keyed with a per-process salt, so it reveals nothing about one."""
    backends: Values = field(repr=False)
    """Search, extract, answer, research, browse and browser backends' kwargs, by backend."""
    data_apis: Values = field(repr=False)
    """Data API vendors' credentials, by vendor, for ``call_data_api``."""

    @property
    def held(self) -> frozenset[str]:
        """The backends this set holds a credential for."""
        return frozenset(self.backends)


class CredentialResolver:
    """Resolves the credential sets gateway.yaml defines, reading each secret's reference on every call."""

    def __init__(self, config: GatewayConfig, environ: Mapping[str, str] | None = None) -> None:
        self._credentials = {credential.id: credential for credential in config.credentials}
        self._sets = {credential_set.id: credential_set.members for credential_set in config.credential_sets}
        self._environ = environ
        self._salt = os.urandom(32)
        self._backends = frozenset(every_provider_name()) - {PROFILE_AUTO}  # a router, not a vendor
        self._catalog = builtin_catalog()

    def resolve(self, set_id: str) -> ResolvedSet:
        """Read every secret of ``set_id`` now.

        Raises:
            CredentialError: for an unknown set, or a member whose secret is missing or names no known vendor or
                value. The message names the credential and the variable or file, never the secret.
        """
        members = self._sets.get(set_id)
        if members is None:
            raise CredentialError(MSG_UNKNOWN_SET.format(set=set_id))
        backends: Values = {}
        data_apis: Values = {}
        owners: dict[str, str] = {}
        digest = hmac.new(self._salt, set_id.encode(), hashlib.sha256)
        for credential in (self._credentials[member] for member in members):
            if credential.vendor in owners:
                raise CredentialError(
                    MSG_VENDOR_TWICE.format(
                        set=set_id, vendor=credential.vendor, first=owners[credential.vendor], second=credential.id
                    )
                )
            owners[credential.vendor] = credential.id
            values = self._read(credential)
            for name in sorted(values):
                digest.update(f"\0{credential.vendor}\0{name}\0{values[name]}".encode())
            self._place(credential, values, backends, data_apis)
        return ResolvedSet(set_id, digest.hexdigest(), backends, data_apis)

    def _read(self, credential: Credential) -> dict[str, str]:
        values: dict[str, str] = {}
        for name, reference in credential.values.items():
            try:
                values[name] = resolve(reference, self._environ).get_secret_value()
            except GatewayConfigError as exc:
                raise CredentialError(
                    MSG_SECRET_MISSING.format(credential=credential.id, vendor=credential.vendor, name=name, reason=exc)
                ) from None
        return values

    def _place(self, credential: Credential, values: dict[str, str], backends: Values, data_apis: Values) -> None:
        """File the values under the backend, the data API vendor, or both, that the credential's vendor names."""
        vendor = credential.vendor
        is_backend = vendor in self._backends
        is_data_api = vendor in self._catalog.names()
        if not (is_backend or is_data_api):
            raise CredentialError(MSG_UNKNOWN_VENDOR.format(credential=credential.id, vendor=vendor))
        if is_backend:
            backends[vendor] = values
        if is_data_api:
            known = set(self._catalog.vendor(vendor).auth.credentials)
            unknown = sorted(set(values) - known)
            if unknown and not is_backend:
                raise CredentialError(
                    MSG_UNKNOWN_VALUE.format(
                        credential=credential.id, vendor=vendor, name=unknown[0], known=", ".join(sorted(known))
                    )
                )
            # A backend's own kwargs (Apify's api_key) need not be its data API's names (api_token).
            if shared := {name: value for name, value in values.items() if name in known}:
                data_apis[vendor] = shared
