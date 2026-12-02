"""The local stdio operator's allowlist of saved Chromium identities."""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

from web_router.constants import MCP_ARG_PROVIDER, PROVIDER_LOCAL
from web_router.exceptions import ConfigurationError
from web_router.providers._local_profile import valid_profile_name

ENV_MCP_BROWSER_PROFILE_ALIASES = "WEB_ROUTER_MCP_BROWSER_PROFILE_ALIASES"
PROFILE_ALIAS = "profile_alias"
MSG_PROFILE_ALIAS_CONFIG = (
    f"{ENV_MCP_BROWSER_PROFILE_ALIASES} must be a JSON object mapping unique aliases to local profile names."
)
MSG_PROFILE_ALIAS_UNKNOWN = "Choose a configured browser profile alias from browser_open's tool schema."
MSG_PROFILE_ALIAS_PROVIDER = "A saved browser profile alias requires provider='local' or an omitted provider."


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    mapping = dict(pairs)
    if len(mapping) != len(pairs):
        raise ValueError
    return mapping


def configured_profiles() -> Mapping[str, str]:
    """Read alias-to-profile names from the process environment at stdio startup."""
    value = os.environ.get(ENV_MCP_BROWSER_PROFILE_ALIASES)
    if value is None:
        return {}
    try:
        mapping = json.loads(value, object_pairs_hook=_unique_object)
    except (ValueError, RecursionError):
        mapping = None
    if not isinstance(mapping, dict) or not all(
        valid_profile_name(alias) and valid_profile_name(profile) for alias, profile in mapping.items()
    ):
        raise ConfigurationError(MSG_PROFILE_ALIAS_CONFIG)
    return MappingProxyType(mapping)


def profile_kwargs(profiles: Mapping[str, str], arguments: Mapping[str, Any]) -> dict[str, Any]:
    """Resolve the public alias to SDK options without echoing input or configuration."""
    if PROFILE_ALIAS not in arguments:
        return {}
    alias = arguments[PROFILE_ALIAS]
    if not isinstance(alias, str) or alias not in profiles:
        raise ConfigurationError(MSG_PROFILE_ALIAS_UNKNOWN)
    if arguments.get(MCP_ARG_PROVIDER) not in (None, PROVIDER_LOCAL):
        raise ConfigurationError(MSG_PROFILE_ALIAS_PROVIDER)
    return {MCP_ARG_PROVIDER: PROVIDER_LOCAL, "profile": profiles[alias], "persist_profile": True}


def require_local_stdio(profiles: Mapping[str, str], remote: bool) -> None:
    if remote and profiles:
        raise ConfigurationError("Saved browser profile aliases are only available over local stdio.")
