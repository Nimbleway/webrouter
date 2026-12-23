"""Router plugins by name: routers another package registers under the ``webrouter.routers`` entry-point group.

Experimental. A package ships a router by declaring it in its own ``pyproject.toml``::

    [project.entry-points."webrouter.routers"]
    my-router = "my_package.router:MyRouter"

and ``WebRouter(router="my-router", router_config={...})`` then builds it with ``MyRouter(**router_config)``,
adapted by :class:`~.plugin_router.PluginRouter`. Nothing is imported until a router of that name is built:
``import web_router`` reads no entry point, and listing names reads only the installed packages' metadata.

A name resolves in this order: :func:`~.registry.register_router`'s, the built-in routers, then an entry point. An
entry point never shadows a built-in router of the same name; once a release drops the built-in, the entry point
serves the name. Two installed packages registering one name is a configuration error, since neither can be meant.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from contextlib import suppress
from importlib import metadata
from typing import Any

from web_router.constants_router_plugins import (
    MSG_PLUGIN_IMPORT,
    MSG_PLUGIN_TWICE,
    PLUGIN_IMPORT_WHY_CHARS,
    ROUTER_PLUGIN_GROUP,
)
from web_router.exceptions import ConfigurationError


def _entry_points() -> list[metadata.EntryPoint]:
    return list(metadata.entry_points(group=ROUTER_PLUGIN_GROUP))


def plugin_names() -> set[str]:
    """Every router name an installed package registers, read from metadata alone."""
    return {entry.name for entry in _entry_points()}


def plugin_dist(name: str) -> str | None:
    """The normalized name of the package that registers ``name``, read from metadata alone; ``None`` when none does."""
    found = {_dist_name(entry) for entry in _entry_points() if entry.name == name}
    return found.pop().lower().replace("_", "-") if len(found) == 1 else None


def _dist_name(entry: metadata.EntryPoint) -> str:
    """The package that registered ``entry``, or its value when its metadata names none."""
    found = getattr(entry, "dist", None)
    return entry.value if found is None else found.name


def _dist(entry: metadata.EntryPoint) -> str:
    """The package that registered ``entry``, as ``name version``, or its value when its metadata says nothing."""
    found = getattr(entry, "dist", None)
    return entry.value if found is None else f"{_dist_name(entry)} {found.version}"


def plugin_factory(name: str) -> Callable[..., Any] | None:
    """The factory that builds the plugin registered as ``name``, adapted; ``None`` when no package registers it.

    The returned factory has the plugin factory's signature, so a ``router_config`` key it does not take, or one it
    needs, is refused by name before it is called, as a registered factory's is.

    Raises:
        ConfigurationError: for a name two packages register, or a plugin that does not import.
    """
    entries = [entry for entry in _entry_points() if entry.name == name]
    if not entries:
        return None
    if len({_dist_name(entry) for entry in entries}) > 1:  # one package seen twice on the path is not a clash
        raise ConfigurationError(MSG_PLUGIN_TWICE.format(name=name, dists=", ".join(sorted(map(_dist, entries)))))
    entry = entries[0]
    dist = _dist(entry)
    try:
        loaded = entry.load()
    except Exception as exc:  # an import error, or a missing attribute: the plugin is broken, not web-router
        why = str(exc)[:PLUGIN_IMPORT_WHY_CHARS]
        raise ConfigurationError(
            MSG_PLUGIN_IMPORT.format(name=name, dist=dist, kind=type(exc).__name__, why=why)
        ) from exc
    return _adapted(name, dist, loaded)


def _adapted(name: str, dist: str, loaded: Any) -> Callable[..., Any]:
    from web_router.routing.plugin_router import plugin_router  # here: plugin_router imports the registry

    def build(**config: Any) -> Any:
        return plugin_router(name, dist, loaded, config)

    with suppress(TypeError, ValueError):  # no signature to read: the call itself decides
        build.__signature__ = inspect.signature(loaded)  # type: ignore[attr-defined]
    return build
