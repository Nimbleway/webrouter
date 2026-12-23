"""Which browser ``local`` launches: the one named, else the first installed where one is looked for."""

from __future__ import annotations

import os
import shutil
import sys
from collections.abc import Callable, Iterator
from pathlib import Path

from web_router._environment import env_value
from web_router.constants import (
    ENV_LOCAL_BROWSER_PATH,
    ENV_PLAYWRIGHT_BROWSERS_PATH,
    LOCAL_BROWSER_LINUX_COMMANDS,
    LOCAL_BROWSER_MAC_PATHS,
    LOCAL_BROWSER_PATH_OPTION,
    LOCAL_BROWSER_WINDOWS_PATHS,
    LOCAL_BROWSER_WINDOWS_ROOTS,
    MSG_LOCAL_BAD_PATH,
    MSG_LOCAL_NO_BROWSER,
    PLAYWRIGHT_CACHE_BY_PLATFORM,
    PLAYWRIGHT_CHROMIUM_DIR_GLOB,
    PLAYWRIGHT_CHROMIUM_EXECUTABLES,
)
from web_router.constants_captcha import GOOGLE_CHROME_MARKERS, MSG_CAPTCHA_NO_CHROMIUM
from web_router.exceptions import ConfigurationError
from web_router.providers._executable import named_executable


def find_browser(explicit: str | None = None) -> str:
    """The Chromium-family executable the ``local`` provider would launch.

    Raises:
        ConfigurationError: if ``explicit`` or ``CHROME_PATH`` names no
            executable, or if none is installed where one is looked for.
    """
    return _find(explicit, _candidates(), MSG_LOCAL_NO_BROWSER)


def find_chromium(explicit: str | None = None) -> str:
    """The executable ``local`` launches when the session loads an extension: Chromium, never Google Chrome.

    Google Chrome ignores the switch that loads one, from version 137. A path the caller names is taken as it is;
    the check that the extension loaded is what catches Google Chrome there.

    Raises:
        ConfigurationError: as :func:`find_browser` does.
    """
    return _find(explicit, _chromium_candidates(), MSG_CAPTCHA_NO_CHROMIUM)


def _find(explicit: str | None, candidates: Iterator[str], none_found: str) -> str:
    named = ((explicit, LOCAL_BROWSER_PATH_OPTION), (env_value(ENV_LOCAL_BROWSER_PATH), ENV_LOCAL_BROWSER_PATH))
    found = named_executable(named, lambda path, source: MSG_LOCAL_BAD_PATH.format(path=path, source=source))
    if found is not None:
        return found
    for candidate in candidates:
        found = shutil.which(candidate)
        if found is not None:
            return found
    raise ConfigurationError(none_found.format(env_var=ENV_LOCAL_BROWSER_PATH, option=LOCAL_BROWSER_PATH_OPTION))


def _chromium_candidates() -> Iterator[str]:
    yield from _playwright_chromium()
    for candidate in _INSTALLED.get(sys.platform, lambda: iter(()))():
        if not any(marker in Path(candidate).as_posix() for marker in GOOGLE_CHROME_MARKERS):
            yield candidate


def _candidates() -> Iterator[str]:
    yield from _INSTALLED.get(sys.platform, lambda: iter(()))()
    yield from _playwright_chromium()


def _mac() -> Iterator[str]:
    return (os.path.expanduser(path) for path in LOCAL_BROWSER_MAC_PATHS)


def _linux() -> Iterator[str]:
    return iter(LOCAL_BROWSER_LINUX_COMMANDS)


def _windows() -> Iterator[str]:
    for root in LOCAL_BROWSER_WINDOWS_ROOTS:
        base = os.environ.get(root)
        if base:
            yield from (str(Path(base, relative)) for relative in LOCAL_BROWSER_WINDOWS_PATHS)


_INSTALLED: dict[str, Callable[[], Iterator[str]]] = {"darwin": _mac, "linux": _linux, "win32": _windows}


def _playwright_chromium() -> Iterator[str]:
    cache = os.environ.get(ENV_PLAYWRIGHT_BROWSERS_PATH) or PLAYWRIGHT_CACHE_BY_PLATFORM.get(sys.platform)
    if not cache:
        return
    root = Path(os.path.expanduser(cache))
    if not root.is_dir():
        return
    # Newest revision first: an older one left behind by a previous install may no longer start.
    for revision in sorted(root.glob(PLAYWRIGHT_CHROMIUM_DIR_GLOB), key=_revision, reverse=True):
        yield from (str(revision / relative) for relative in PLAYWRIGHT_CHROMIUM_EXECUTABLES)


def _revision(directory: Path) -> int:
    number = directory.name.rpartition("-")[2]
    return int(number) if number.isdigit() else -1
