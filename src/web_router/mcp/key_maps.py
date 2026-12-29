"""What a key would change here, per method: the capabilities resource's ``keyless``, ``unlock`` and ``raise_limits``.

``unlock`` names keys that add a backend; ``raise_limits`` names keys of backends ``auto`` already runs keyless,
which lift that backend's keyless limits and, where only ``auto`` reaches it keyless, let the caller name it.
"""

from __future__ import annotations

import os
from typing import Any

from web_router.mcp.env_credentials import OPTIONAL_KEYS_BY_PROVIDER
from web_router.mcp.methods import EACH_METHOD, variables
from web_router.registry_methods import KEYLESS_BY_METHOD, keyless_by_method


def key_maps() -> dict[str, Any]:
    """The capabilities resource's ``keyless``, ``unlock`` and ``raise_limits``, in that order."""
    return {"keyless": keyless_by_method(), "unlock": unlock(), "raise_limits": raise_limits()}


def unlock() -> dict[str, dict[str, list[str]]]:
    """Per method, the backends no key has reached yet and the variables that would add each -- names only.

    A backend ``auto`` already runs keyless is left out: its key adds no backend, see :func:`raise_limits`.
    """
    return _missing_keys(keyless=False)


def raise_limits() -> dict[str, dict[str, list[str]]]:
    """Per method, the backends ``auto`` runs keyless whose key is not set, and the variables that would set it.

    A backend whose key is optional, such as Jina Reader's, is listed too: it is configured without one.
    """
    found = _missing_keys(keyless=True)
    for method, providers in KEYLESS_BY_METHOD.items():
        for provider in providers:
            if unset := [name for name in OPTIONAL_KEYS_BY_PROVIDER.get(provider, ()) if not os.environ.get(name)]:
                found.setdefault(method, {})[provider] = unset
    return found


def _missing_keys(*, keyless: bool) -> dict[str, dict[str, list[str]]]:
    """Per method, each backend with no key here, split by whether ``auto`` runs it keyless."""
    found: dict[str, dict[str, list[str]]] = {}
    for method in EACH_METHOD:
        configured = set(method.configured())
        free = set(KEYLESS_BY_METHOD.get(method.key, ()))
        missing = {
            provider: [name for name in variables(method, provider, env) if not os.environ.get(name)]
            for provider, env in method.env.items()
            if env and provider not in configured and (provider in free) == keyless
        }
        if missing:
            found[method.key] = missing
    return found
