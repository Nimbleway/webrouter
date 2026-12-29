"""The named-path step every local binary backend shares: ``local``, ``obscura`` and ``lightpanda``."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Iterable

from web_router._environment import environment
from web_router.exceptions import ConfigurationError


def named_executable(named: Iterable[tuple[str | None, str]], bad_path: Callable[[str, str], str]) -> str | None:
    """The executable the first non-empty ``(value, source)`` pair names, or ``None`` when none names one.

    ``~`` is expanded. ``which`` keeps the directory of a path that has one, so ``PATH`` is not searched for it.

    Raises:
        ConfigurationError: With ``bad_path(value, source)`` when the first named value is not an executable file;
            a later pair is never tried in its place.
    """
    for value, source in named:
        if value:
            found = shutil.which(os.path.expanduser(value))
            if found is None:
                raise ConfigurationError(bad_path(value, source))
            return found
    return None


def executable_for(find: Callable[[str | None], str], explicit: str | None, reads_environment: bool) -> str:
    """``find(explicit)`` under the switch the backend was built with, so one built with ``use_environment=False``
    reads no path variable when called, as it read none when built."""
    with environment(reads_environment):
        return find(explicit)
