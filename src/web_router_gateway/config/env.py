"""``WEB_ROUTER_GATEWAY_*`` variables fill what gateway.yaml leaves out, and never override it silently."""

from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from web_router_gateway.constants import (
    ENV_FIELDS,
    ENV_LISTS,
    ENV_MASTER_KEY_FILE,
    ENV_PREFIX,
    ENV_SECRETS,
    MSG_BOTH_MASTER_KEYS,
    MSG_ENV_CONFLICT,
    REF_ENV,
    REF_FILE,
)
from web_router_gateway.errors import GatewayConfigError

_ABSENT = object()


def apply_environment(document: Mapping[str, Any], environ: Mapping[str, str]) -> dict[str, Any]:
    """A copy of the parsed file with each set variable placed where the file has nothing.

    A plain setting that disagrees with the file is an error. A secret's variable becomes a reference to
    itself, and the file wins outright: it may name that very variable, as ``env:...DATABASE_URL``.
    """
    merged = copy.deepcopy(dict(document))
    for name, path in ENV_FIELDS.items():
        value = environ.get(name, "")
        if not value:
            continue
        setting: Any = [part.strip() for part in value.split(",") if part.strip()] if name in ENV_LISTS else value
        current = _get(merged, path)
        if current is _ABSENT:
            _set(merged, path, setting)
        elif _as_text(current) != _as_text(setting):
            raise GatewayConfigError(MSG_ENV_CONFLICT.format(name=name, field=".".join(path)))
    key_file = environ.get(ENV_MASTER_KEY_FILE, "")
    if key_file and environ.get(f"{ENV_PREFIX}MASTER_KEY"):
        raise GatewayConfigError(MSG_BOTH_MASTER_KEYS)
    references = {path: REF_ENV + name for name, path in ENV_SECRETS.items() if environ.get(name)}
    if key_file:
        references[("secrets", "master_key")] = REF_FILE + key_file
    for path, reference in references.items():
        if _get(merged, path) is _ABSENT:
            _set(merged, path, reference)
    return merged


def _get(document: dict[str, Any], path: tuple[str, ...]) -> Any:
    node: Any = document
    for key in path:
        if not isinstance(node, dict) or node.get(key) is None:
            return _ABSENT
        node = node[key]
    return node


def _set(document: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
    node = document
    for key in path[:-1]:
        child = node.get(key)
        if child is None:
            child = node[key] = {}
        if not isinstance(child, dict):
            return  # the file's own value is malformed; validation reports it
        node = child
    node[path[-1]] = value


def _as_text(value: Any) -> Any:
    if isinstance(value, list | tuple):
        return [str(item) for item in value]
    return str(value)
