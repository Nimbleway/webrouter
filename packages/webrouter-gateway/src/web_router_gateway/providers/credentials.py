"""Turn one credential set into the values one router needs, read from the references gateway.yaml registers
or, for a ``stored: true`` credential, from the Gateway's encrypted store.

Only a secret an operator registered under ``credentials:`` is ever read: the process environment is never scanned,
and a router built from a :class:`ResolvedSet` reads nothing else. A secret that is missing, empty or unreadable
fails the whole set closed. Every secret is read again on each resolve, so a rotated file or variable is picked up
by the next call, and :attr:`ResolvedSet.fingerprint` says whether anything changed.
"""

from __future__ import annotations

import contextlib
import hashlib
import hmac
import os
from collections.abc import Mapping
from dataclasses import dataclass, field

from sqlalchemy import Engine

from web_router.registry_answer import every_provider_name
from web_router.vendors.catalog import get_catalog
from web_router_gateway.config.refs import all_utf8, resolve
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.config.schema_access import Credential
from web_router_gateway.constants_providers import (
    MSG_SECRET_MISSING,
    MSG_SECRET_NOT_UTF8,
    MSG_UNKNOWN_SET,
    MSG_UNKNOWN_VALUE,
    MSG_UNKNOWN_VENDOR,
    MSG_VENDOR_TWICE,
    PROFILE_AUTO,
)
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.providers.errors import CredentialError
from web_router_gateway.secrets import SecretsError, unlock
from web_router_gateway.secrets.constants import MSG_NO_ENGINE, MSG_NO_VAULT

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
    routing: dict[str, str] = field(repr=False, default_factory=dict)
    """Each routing profile's decider key that could be read, by profile; one that could not is left out."""

    @property
    def held(self) -> frozenset[str]:
        """The backends this set holds a credential for."""
        return frozenset(self.backends)


class CredentialResolver:
    """Resolves the credential sets gateway.yaml defines, reading each secret on every call.

    ``engine`` is the database that holds the ``stored: true`` credentials.

    Raises:
        SecretsError: when gateway.yaml has one and the database holds none, or its master key is absent or wrong.
    """

    def __init__(
        self, config: GatewayConfig, environ: Mapping[str, str] | None = None, engine: Engine | None = None
    ) -> None:
        self._credentials = {credential.id: credential for credential in config.credentials}
        self._sets = {credential_set.id: credential_set.members for credential_set in config.credential_sets}
        self._environ = environ
        stored = any(credential.stored for credential in config.credentials)
        self._vault = unlock(engine, config, environ) if stored and engine is not None else None
        if stored and self._vault is None:
            raise SecretsError(MSG_NO_ENGINE if engine is None else MSG_NO_VAULT)
        self._salt = os.urandom(32)
        self._routing = {profile.id: profile.secret for profile in config.routing.profiles if profile.secret}
        self._backends = frozenset(every_provider_name()) - {PROFILE_AUTO}  # a router, not a vendor
        self._catalog = get_catalog()  # the catalog the routers call data APIs from

    def resolve(self, set_id: str) -> ResolvedSet:
        """Read every secret of ``set_id`` now.

        Raises:
            CredentialError: for an unknown set, or a member whose secret is missing or not UTF-8, or names no known
                vendor or value. The message holds no secret and no name from gateway.yaml or the caller.
        """
        members = self._sets.get(set_id)
        if members is None:
            raise CredentialError(MSG_UNKNOWN_SET)
        backends: Values = {}
        data_apis: Values = {}
        owners: set[str] = set()
        digest = hmac.new(self._salt, digestmod=hashlib.sha256)
        for credential in (self._credentials[member] for member in members):
            if credential.vendor in owners:
                raise CredentialError(MSG_VENDOR_TWICE)
            owners.add(credential.vendor)
            values = self._read(credential)
            if not all_utf8(values.values()):
                raise CredentialError(MSG_SECRET_NOT_UTF8)
            for name in sorted(values):
                digest.update(f"\0{credential.vendor}\0{name}\0{values[name]}".encode())
            self._place(credential, values, backends, data_apis)
        routing = self._routing_keys(digest)
        return ResolvedSet(set_id, digest.hexdigest(), backends, data_apis, routing)

    def _routing_keys(self, digest: hmac.HMAC) -> dict[str, str]:
        """Every profile's decider key, read now and folded into ``digest``, so rotating one retires its routers.

        A key that cannot be read is left out: only a router on that profile then fails, when it is built.
        """
        keys: dict[str, str] = {}
        for profile_id, reference in sorted(self._routing.items()):
            with contextlib.suppress(GatewayConfigError):
                keys[profile_id] = resolve(reference, self._environ).get_secret_value()
            # surrogatepass: a variable's byte that is not UTF-8 must fail this profile's router, not every lease
            digest.update(f"\0routing\0{profile_id}\0{keys.get(profile_id, '')}".encode(errors="surrogatepass"))
        return keys

    def _read(self, credential: Credential) -> dict[str, str]:
        try:
            if credential.stored and self._vault is not None:
                return self._vault.read(credential.id)
            references = credential.values.items()
            return {name: resolve(reference, self._environ).get_secret_value() for name, reference in references}
        except SecretsError as exc:  # fixed text, with the cause and no name from gateway.yaml
            raise CredentialError(str(exc)) from None
        except GatewayConfigError:
            raise CredentialError(MSG_SECRET_MISSING) from None

    def _place(self, credential: Credential, values: dict[str, str], backends: Values, data_apis: Values) -> None:
        """File the values under the backend, the data API vendor, or both, that the credential's vendor names."""
        vendor = credential.vendor
        is_backend = vendor in self._backends
        is_data_api = vendor in self._catalog.names()
        if not (is_backend or is_data_api):
            raise CredentialError(MSG_UNKNOWN_VENDOR)
        if is_backend:
            backends[vendor] = values
        if is_data_api:
            known = set(self._catalog.vendor(vendor).auth.credentials)
            if set(values) - known and not is_backend:
                raise CredentialError(MSG_UNKNOWN_VALUE.format(vendor=vendor, known=", ".join(sorted(known))))
            # A backend's own kwargs (Apify's api_key) need not be its data API's names (api_token).
            if shared := {name: value for name, value in values.items() if name in known}:
                data_apis[vendor] = shared
