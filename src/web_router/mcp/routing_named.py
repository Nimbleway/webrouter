"""The router the operator names for ``web_run``: a built-in one's config, name and hosts, or an imported one.

Experimental. ``WEB_ROUTER_MCP_ROUTER`` may name any built-in router, and
``WEB_ROUTER_MCP_ROUTER_CONFIG`` holds its ``router_config`` as a JSON object,
both read once at startup from the process environment, before any ``.env``
file is loaded. Each key a router would read -- ``api_key_env``'s variable, or
a preset's -- is read then and put in its config as ``api_key``
(:mod:`.routing_keys`), so the router never reads the environment again. The capabilities resource names
the router and each service it would send the prompt to, as scheme and host.
"""

from __future__ import annotations

import functools
import importlib
import json
from collections.abc import Mapping
from typing import Any

from web_router._urls import host_of
from web_router.constants_fallback import (
    FALLBACK_CUSTOM_NAME,
    FALLBACK_DISPLAY_NAME,
    FALLBACK_MEMBERS_KEY,
    FALLBACK_NAME_KEY,
    FALLBACK_ROUTER_NAME,
)
from web_router.constants_mcp import ENV_MCP_ROUTER, MCP_MSG_ROUTER_IMPORT, MCP_MSG_ROUTER_SPEC
from web_router.constants_mcp_router import (
    ENV_MCP_ROUTER_CONFIG,
    MCP_MSG_CONFIG_TOO_DEEP,
    MCP_MSG_ROUTER_CONFIG,
    MCP_WHY_NOT_JSON,
    MCP_WHY_NOT_OBJECT,
)
from web_router.exceptions import ConfigurationError
from web_router.mcp.routing_keys import DECIDER_PRESETS, builds_bare, captured_key, hostname, target_url
from web_router.routing.invoke import RouterLike
from web_router.routing.registry import available_routers


def read_config(env: Mapping[str, str], name: str | None) -> dict[str, Any] | None:
    """The config ``WEB_ROUTER_MCP_ROUTER_CONFIG`` sets for router ``name``, keys captured from ``env``.

    ``None`` when it is unset, unless ``name`` builds with no config: its key is read now all the same.

    Raises:
        ConfigurationError: for a value that is not a JSON object, one nested too deeply to read, or a key
            :func:`.routing_keys.captured_key` refuses. The message never quotes the value, which may hold a key.
    """
    raw = env.get(ENV_MCP_ROUTER_CONFIG)
    if raw is None:
        return _captured({}, env, name) if builds_bare(name) else None
    try:
        captured: dict[str, Any] = _captured(_config_object(raw), env, name)
    except RecursionError:
        raise ConfigurationError(MCP_MSG_CONFIG_TOO_DEEP) from None
    return captured


def _config_object(raw: str) -> dict[str, Any]:
    try:
        parsed = json.loads(raw)
    except ValueError:
        why = MCP_WHY_NOT_JSON
    else:
        if isinstance(parsed, dict):
            return parsed
        why = MCP_WHY_NOT_OBJECT
    raise ConfigurationError(MCP_MSG_ROUTER_CONFIG.format(env_var=ENV_MCP_ROUTER_CONFIG, why=why))


def _own_name(value: dict[str, Any], name: str | None) -> str | None:
    """The router a mapping configures: the ``name`` it holds, as a ``fallback`` member does, else ``name``.

    Stripped, as the registry strips a name it resolves, so ``"llm "`` finds the ``llm`` presets.
    """
    own = value.get(FALLBACK_NAME_KEY)
    return own.strip() if isinstance(own, str) else name


def _captured(value: Any, env: Mapping[str, str], name: str | None) -> Any:
    """``value`` with each router's key read now from ``env`` and put in it as ``api_key``."""
    if isinstance(value, list):
        return [_captured(item, env, None) for item in value]
    if not isinstance(value, dict):
        return value
    own = _own_name(value, name)
    out = {
        key: [_member(member, env) for member in item]
        if key == FALLBACK_MEMBERS_KEY and own == FALLBACK_ROUTER_NAME and isinstance(item, list)
        else _captured(item, env, None)
        for key, item in value.items()
    }
    return captured_key(own, out, env)


def _member(member: Any, env: Mapping[str, str]) -> Any:
    """A ``fallback`` member, keys captured: one named alone that reads a preset's key becomes ``{"name": ...}``.

    Only a ``fallback`` router's own ``routers`` list is read so: another router's setting of that name is its own.
    """
    if isinstance(member, str) and builds_bare(member.strip()):
        return captured_key(member.strip(), {FALLBACK_NAME_KEY: member.strip()}, env)
    return _captured(member, env, None)


def hosts_in(config: object, name: str | None = None) -> list[str]:
    """Each service ``config`` posts to, at any depth, a preset's included, as scheme and host, once each."""
    found: list[str] = []
    if isinstance(config, list):
        for item in config:
            found.extend(hosts_in(item))
    elif isinstance(config, dict):
        if (url := target_url(_own_name(config, name), config)) is not None:
            found.append(host_of(url))
        for item in config.values():
            found.extend(hosts_in(item))
    return list(dict.fromkeys(found))


def display_name(name: str, config: Mapping[str, Any] | None) -> str:
    """What the capabilities resource calls a built-in router, as the decision record names it once built.

    ``fallback(<member>, ...)``; ``llm(<host>)``, ``systemone(<host>)`` and ``gemini(<host>)``, the host alone; else ``name(<scheme>://<host>)``.
    """
    try:
        return _display_name(name, config)
    except RecursionError:
        raise ConfigurationError(MCP_MSG_CONFIG_TOO_DEEP) from None


def _display_name(name: str, config: Mapping[str, Any] | None) -> str:
    config = config or {}
    members = config.get(FALLBACK_MEMBERS_KEY)
    if name == FALLBACK_ROUTER_NAME and isinstance(members, list):
        return FALLBACK_DISPLAY_NAME.format(members=", ".join(_member_name(member) for member in members))
    url = target_url(name, config)
    if url is None:
        return name
    return f"{name}({hostname(url) if name in DECIDER_PRESETS else host_of(url)})"


def _member_name(member: object) -> str:
    if isinstance(member, str):
        return _display_name(member.strip(), None)
    if isinstance(member, dict) and isinstance(member.get(FALLBACK_NAME_KEY), str):
        return _display_name(member[FALLBACK_NAME_KEY].strip(), member)
    return FALLBACK_CUSTOM_NAME


def imported(spec: str) -> RouterLike:
    """The object ``<module>:<attribute>`` names; the attribute may be dotted."""
    module_name, _, attribute = spec.partition(":")
    if not module_name or not attribute:
        known = ", ".join(available_routers())
        raise ConfigurationError(MCP_MSG_ROUTER_SPEC.format(env_var=ENV_MCP_ROUTER, value=spec, known=known))
    try:
        module = importlib.import_module(module_name)
        found: RouterLike = functools.reduce(getattr, attribute.split("."), module)
    except (ImportError, AttributeError) as exc:
        raise ConfigurationError(MCP_MSG_ROUTER_IMPORT.format(env_var=ENV_MCP_ROUTER, value=spec, error=exc)) from exc
    return found
