"""What a ``router_config`` its factory's signature refuses is answered with. It names the keys, never their values."""

from __future__ import annotations

import inspect
from collections.abc import Collection, Mapping

from web_router.constants_invoke import MSG_ROUTER_CONFIG_MISSING, MSG_ROUTER_CONFIG_UNKNOWN

_NEWER_NAME = {"prefer": "optimize_for"}


def config_refusal(
    name: str, params: Mapping[str, inspect.Parameter], config: Collection[str], held: Collection[str]
) -> str:
    """The message for keys of ``config`` that ``params`` do not take, else for the ones they need.

    ``held`` are keys taken out before the factory is called, so they are not unknown. A factory that takes
    ``prefer`` takes ``optimize_for`` too, unless any key reaches it, so both lists name the newer one.
    """
    named = (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    takes = [p.name for p in params.values() if p.kind in named]
    open_ended = any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values())
    unknown = [] if open_ended else sorted(repr(key) for key in config if key not in (*takes, *held))
    needed = [key for key in takes if params[key].default is params[key].empty and key not in config]
    if "prefer" in takes and (held or not open_ended):
        takes = list(dict.fromkeys(_NEWER_NAME.get(key, key) for key in takes))
        needed = [_NEWER_NAME.get(key, key) for key in needed]
    if unknown:
        return MSG_ROUTER_CONFIG_UNKNOWN.format(name=name, keys=", ".join(unknown), takes=", ".join(takes) or "none")
    return MSG_ROUTER_CONFIG_MISSING.format(name=name, keys=", ".join(map(repr, needed)))
