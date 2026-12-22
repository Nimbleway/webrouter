"""Where vendor credentials come from.

A call asks a :class:`CredentialSource` for each value its vendor's file names
and never reads the environment itself. Today that is the process environment
(and the ``.env`` the MCP server loads into it), or values passed to the
router; a hosted vault holding OAuth apps for the user is one more source, and
nothing that sends a call has to change to use it.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from typing import Protocol, runtime_checkable

from web_router.vendors.schema import Vendor, VendorEndpoint, placeholders
from web_router.vendors.schema_auth import condition_setting
from web_router.vendors.types import VendorSummary


@runtime_checkable
class CredentialSource(Protocol):
    """Answers "what is ``name`` for ``vendor``?", or ``None`` when it does not know.

    ``env`` is the variables the vendor's file lists for that value, in order,
    for the sources that read the environment; others may ignore it.
    """

    def get(self, vendor: str, name: str, env: Sequence[str]) -> str | None: ...


class EnvCredentials:
    """Values from the process environment: the first of the file's variables that is set and not blank."""

    def get(self, vendor: str, name: str, env: Sequence[str]) -> str | None:
        for variable in env:
            value = (os.environ.get(variable) or "").strip()
            if value:
                return value
        return None


class MappingCredentials:
    """Values passed in code, as ``{vendor: {name: value}}``."""

    def __init__(self, values: Mapping[str, Mapping[str, str]]) -> None:
        self._values = {vendor: dict(names) for vendor, names in values.items()}

    def get(self, vendor: str, name: str, env: Sequence[str]) -> str | None:
        value = (self._values.get(vendor, {}).get(name) or "").strip()
        return value or None


class ChainedCredentials:
    """The first source that knows a value wins."""

    def __init__(self, *sources: CredentialSource) -> None:
        self.sources = sources

    def get(self, vendor: str, name: str, env: Sequence[str]) -> str | None:
        for source in self.sources:
            value = source.get(vendor, name, env)
            if value:
                return value
        return None


def credential_source(
    vendor_credentials: CredentialSource | Mapping[str, Mapping[str, str]] | None,
    *,
    use_environment: bool = True,
) -> CredentialSource:
    """What a router built with ``vendor_credentials=`` reads: those values, then the environment unless off."""
    if vendor_credentials is None:
        return EnvCredentials() if use_environment else MappingCredentials({})
    # Mapping first: a dict has a get() too, so it would pass for a source.
    if isinstance(vendor_credentials, Mapping):
        passed = MappingCredentials(vendor_credentials)
        return ChainedCredentials(passed, EnvCredentials()) if use_environment else passed
    return vendor_credentials


def required_credentials(
    vendor: Vendor,
    selected: Sequence[str] | None,
    settings: Mapping[str, str],
    *,
    host: str | None = None,
    raw_path: str | None = None,
) -> set[str]:
    """The explicit endpoint list, or the vendor's unconditional and active conditional credentials."""
    if selected is not None:
        return set(selected)
    required = {name for name, spec in vendor.auth.credentials.items() if spec.required}
    for injection in vendor.auth.inject:
        conditional = injection.hosts is not None or injection.raw_path_prefixes is not None or injection.when
        if injection.optional or not conditional:
            continue
        if injection.matches_target(host, raw_path) and injection.matches_settings(settings):
            required.update(placeholders(injection.value) & vendor.auth.credentials.keys())
    return required


def missing_credentials(
    vendor: Vendor, source: CredentialSource, endpoint: VendorEndpoint | None = None, *, host: str | None = None
) -> list[str]:
    """The first-choice variable of each required credential that the source does not hold."""
    selected = endpoint.credentials if endpoint is not None else None
    condition_names = {
        setting_name
        for injection in vendor.auth.inject
        if not injection.optional
        for name, value in (injection.when or {}).items()
        for setting_name in (name, condition_setting(value))
        if setting_name is not None
    }
    settings = {}
    if selected is None:
        for name in condition_names:
            setting = vendor.settings[name]
            value = source.get(vendor.vendor, name, setting.env) or setting.default
            if value is not None:
                settings[name] = value
    needed = required_credentials(vendor, selected, settings, host=endpoint.host if endpoint is not None else host)
    return [
        spec.env[0]
        for name, spec in vendor.auth.credentials.items()
        if name in needed and not source.get(vendor.vendor, name, spec.env)
    ]


def summarize(vendor: Vendor, source: CredentialSource) -> VendorSummary:
    """One vendor's listing row, including the credentials required by its named hosts."""
    missing = missing_credentials(vendor, source)
    if any(injection.hosts is not None for injection in vendor.auth.inject):
        for host in vendor.hosts:
            missing.extend(missing_credentials(vendor, source, host=host))
        missing = list(dict.fromkeys(missing))
    return VendorSummary(
        vendor=vendor.vendor,
        name=vendor.name,
        category=vendor.category,
        summary=vendor.summary,
        docs_url=vendor.docs_url,
        endpoint_count=len(vendor.endpoints),
        configured=not missing,
        missing=missing,
    )
