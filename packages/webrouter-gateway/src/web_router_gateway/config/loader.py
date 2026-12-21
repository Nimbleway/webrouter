"""Load gateway.yaml and the environment into one validated, locked :class:`GatewayConfig`."""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from web_router_gateway.config.env import apply_environment
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.constants import (
    ENV_CONFIG,
    HIDDEN,
    ID_SECTIONS,
    MSG_BAD_YAML,
    MSG_CONFIG_UNREADABLE,
    MSG_DUPLICATE_KEY,
    MSG_INVALID,
    MSG_NO_FILE,
    MSG_NOT_A_MAPPING,
    MSG_TOO_DEEP,
)
from web_router_gateway.errors import GatewayConfigError, read_error_reason


@dataclass(frozen=True)
class LoadedConfig:
    """The configuration, the file it came from, and what that file set.

    What the file sets is locked: no admin surface may change it. A section of entries with ids
    locks each entry the file defines, so the database may still hold more of them.
    """

    config: GatewayConfig
    path: Path | None
    locked: frozenset[str]

    def is_locked(self, section: str, item_id: str | None = None) -> bool:
        return (f"{section}.{item_id}" if item_id is not None else section) in self.locked


def load_config(path: str | Path | None = None, environ: Mapping[str, str] | None = None) -> LoadedConfig:
    """Read ``path``, else ``WEB_ROUTER_GATEWAY_CONFIG``, else no file; then the variables; then validate.

    Raises :class:`GatewayConfigError` with every problem found. Secrets stay references here.
    """
    env = os.environ if environ is None else environ
    chosen = Path(path) if path is not None else (Path(env[ENV_CONFIG]) if env.get(ENV_CONFIG) else None)
    document = read_document(chosen) if chosen else {}
    data = apply_environment(document, env)
    try:
        config = GatewayConfig.model_validate(data)
    except ValidationError as exc:
        raise GatewayConfigError(_describe(exc, str(chosen or "environment"), data)) from None
    return LoadedConfig(config=config, path=chosen, locked=_locks(document))


def read_document(path: Path) -> dict[str, Any]:
    """The parsed file: a mapping, with duplicate keys refused rather than silently last-one-wins."""
    try:
        text = path.read_text(encoding="utf-8")
    except (FileNotFoundError, IsADirectoryError):
        raise GatewayConfigError(MSG_NO_FILE.format(path=path)) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise GatewayConfigError(MSG_CONFIG_UNREADABLE.format(path=path, reason=read_error_reason(exc))) from None
    try:
        document = yaml.load(text, Loader=_StrictLoader)  # a SafeLoader subclass
    except _DuplicateKeyError as exc:
        key = repr(exc.key) if _plain(exc.key) else HIDDEN  # a number may be a secret
        raise GatewayConfigError(MSG_DUPLICATE_KEY.format(path=path, key=key, line=exc.line)) from None
    except yaml.MarkedYAMLError as exc:
        mark = exc.problem_mark
        line, column = (mark.line + 1, mark.column + 1) if mark else (0, 0)
        problem = _QUOTED.sub(HIDDEN, exc.problem or "")
        raise GatewayConfigError(MSG_BAD_YAML.format(path=path, line=line, column=column, problem=problem)) from None
    except (yaml.YAMLError, ValueError) as exc:  # a character YAML does not allow, or a value its tag refuses
        raise GatewayConfigError(MSG_CONFIG_UNREADABLE.format(path=path, reason=type(exc).__name__)) from None
    except RecursionError:  # blocks nested thousands deep
        raise GatewayConfigError(MSG_TOO_DEEP.format(path=path)) from None
    if document is None:
        return {}
    if not isinstance(document, dict):
        raise GatewayConfigError(MSG_NOT_A_MAPPING.format(path=path))
    try:
        cleaned: dict[str, Any] = _without_nulls(document)
    except RecursionError:  # an anchor whose own block refers back to it, as `a: &x [*x]`
        raise GatewayConfigError(MSG_TOO_DEEP.format(path=path)) from None
    return cleaned


def _without_nulls(value: Any) -> Any:
    """Drop every `key: null`, at any depth: a null sets nothing, exactly like leaving the key out."""
    if isinstance(value, dict):
        return {key: _without_nulls(item) for key, item in value.items() if item is not None}
    if isinstance(value, list):
        return [_without_nulls(item) for item in value]
    return value


class _DuplicateKeyError(Exception):
    def __init__(self, key: object, line: int) -> None:
        super().__init__(key)
        self.key, self.line = key, line


_MERGE_TAG = "tag:yaml.org,2002:merge"


class _StrictLoader(yaml.SafeLoader):  # type: ignore[misc,unused-ignore]  # typed only where types-PyYAML is installed
    def compose_mapping_node(self, anchor: Any) -> yaml.MappingNode:
        # Checked as written, before any `<<: *anchor` merge flattens an anchored block in place.
        node: yaml.MappingNode = super().compose_mapping_node(anchor)
        seen: set[Any] = set()
        for key_node, _ in node.value:
            if not isinstance(key_node, yaml.ScalarNode):  # a collection as key is the constructor's own error
                continue
            key = "<<" if key_node.tag == _MERGE_TAG else self.construct_object(key_node)
            if key in seen:
                raise _DuplicateKeyError(key, key_node.start_mark.line + 1)
            seen.add(key)
        return node


def _locks(document: Mapping[str, Any]) -> frozenset[str]:
    locks: set[str] = set()
    for section, value in document.items():
        if section in ID_SECTIONS:  # validated: a list of entries, each with an id
            locks.update(f"{section}.{entry['id']}" for entry in value)
        elif _sets_anything(value):  # a section left empty, or holding only nulls, sets nothing
            locks.add(str(section))
    return frozenset(locks)


def _sets_anything(value: Any) -> bool:
    return any(_sets_anything(item) for item in value.values()) if isinstance(value, dict) else True


# How a gateway.yaml key reads. Anything else, such as a secret pasted as a key, is never printed.
_PLAIN_KEY = re.compile(r"<<|[a-z][a-z_-]{0,39}")
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")  # the text PyYAML quotes from the file


def _plain(part: object) -> bool:
    return isinstance(part, str) and _PLAIN_KEY.fullmatch(part) is not None


def _where(loc: tuple[int | str, ...], document: Any) -> str:
    """The location, printing a number only where it indexes a list: as a mapping key it may be a secret."""
    parts, node = [], document
    for part in loc:
        is_index = isinstance(node, list) and isinstance(part, int)
        parts.append(str(part) if is_index or _plain(part) else HIDDEN)
        node = node[part] if is_index else node.get(part) if isinstance(node, dict) else None
    return ".".join(parts) or "(top level)"


def _describe(exc: ValidationError, source: str, document: Mapping[str, Any]) -> str:
    """Where and why, never the offending value: it may be a secret pasted where a reference belongs."""
    problems = [
        f"- {_where(error['loc'], document)}: " + error["msg"].removeprefix("Value error, ")
        for error in exc.errors(include_input=False, include_url=False)
    ]
    return MSG_INVALID.format(source=source, count=len(problems), problems="\n".join(problems))
