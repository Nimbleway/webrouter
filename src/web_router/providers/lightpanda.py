"""Lightpanda provider: a Lightpanda browser launched on this machine, driven over CDP.

Keyless and opt-in: it is in no ``auto`` chain, so a caller names it, as ``obscura`` is named for extract. Each
session is one ``lightpanda serve`` process of a binary the caller installed (github.com/lightpanda-io/browser),
listening on loopback. Lightpanda runs pages' JavaScript without drawing them, so it starts in a fraction of a
second and holds a fraction of Chromium's memory; a screenshot shows text and links but no images or layout, and its
user agent names it, so a site that turns automated browsers away sees one.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import ClassVar

from pydantic import SecretStr

from web_router.constants import (
    LOCAL_BROWSER_LOG_FILE,
    LOCAL_BROWSER_LOG_TAIL,
    LOCAL_BROWSER_PATH_OPTION,
    LOCAL_BROWSER_STARTUP_POLL,
    LOCAL_BROWSER_STARTUP_TIMEOUT,
    MSG_LOCAL_DID_NOT_START,
    MSG_LOCAL_EXITED,
    MSG_LOCAL_LOG_TAIL,
    MSG_LOCAL_STARTUP_TIMEOUT,
)
from web_router.constants_lightpanda import (
    ENV_LIGHTPANDA_PATH,
    LIGHTPANDA_CDP_URL,
    LIGHTPANDA_COMMAND,
    LIGHTPANDA_LISTENING,
    LIGHTPANDA_SERVE_ARGV,
    LIGHTPANDA_TEMP_PREFIX,
    MSG_LIGHTPANDA_BAD_PATH,
    MSG_LIGHTPANDA_HEADED,
    MSG_LIGHTPANDA_NO_PROVIDER_OPTIONS,
    MSG_LIGHTPANDA_NOT_FOUND,
    PROVIDER_LIGHTPANDA,
)
from web_router.exceptions import ConfigurationError, ProviderError, UnsupportedParameterError
from web_router.providers.local import Launched, LocalBrowserProvider, log_text
from web_router.types import BrowserRequest, BrowserSession


class LightpandaBrowserProvider(LocalBrowserProvider):
    """Launches ``lightpanda serve`` on this machine and hands back its CDP endpoint.

    Each session runs in its own process, which listens on ``127.0.0.1`` only and is stopped at release, when its
    ``timeout`` runs out, by :meth:`close`, and at process exit, as ``local``'s browsers are. Discovery checks
    ``executable_path``, then ``LIGHTPANDA_PATH``, then ``lightpanda`` on ``PATH``; a named path that is not an
    executable file raises rather than falling through.

    Maps ``headless`` and ``timeout``. Lightpanda draws no window, so ``headless=False`` is refused, as is any
    ``provider_options``; ``viewport`` and the profile options are not mapped, so the base class refuses them.

    A handle opens a page of its own rather than adopting the one the browser starts with, which answers no
    navigation (:data:`~web_router.constants_browse.BROWSER_OWN_PAGE_PROVIDERS`).
    """

    name: ClassVar[str] = PROVIDER_LIGHTPANDA
    supported_parameters: ClassVar[frozenset[str]] = frozenset({"headless", "timeout"})

    def _open(self, request: BrowserRequest) -> BrowserSession:
        if request.headless is False:
            raise UnsupportedParameterError(
                self.name, {"headless"}, values={"headless": False}, detail=MSG_LIGHTPANDA_HEADED
            )
        if request.provider_options:
            raise UnsupportedParameterError(self.name, {"provider_options"}, detail=MSG_LIGHTPANDA_NO_PROVIDER_OPTIONS)
        executable = find_lightpanda(self.executable_path)
        root = Path(tempfile.mkdtemp(prefix=LIGHTPANDA_TEMP_PREFIX))
        try:
            # A file, not a pipe: a pipe nobody drains fills up and stalls the server, and the file can be quoted.
            with open(root / LOCAL_BROWSER_LOG_FILE, "wb") as log:
                command = [executable, *LIGHTPANDA_SERVE_ARGV]
                process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        except BaseException:
            shutil.rmtree(root, ignore_errors=True)
            raise
        launched = Launched(process, root)
        try:
            port = self._wait_for_port(launched, executable)
        except BaseException:
            self._failed_start(launched)
            raise
        session_id = uuid.uuid4().hex
        self._track(launched, session_id, request.timeout)
        return BrowserSession(
            provider=self.name,
            session_id=session_id,
            cdp_url=SecretStr(LIGHTPANDA_CDP_URL.format(port=port)),
            raw={"pid": process.pid, "executable": executable, "port": port},
        )

    def _wait_for_port(self, launched: Launched, executable: str) -> int:
        deadline = time.monotonic() + LOCAL_BROWSER_STARTUP_TIMEOUT
        while True:
            log = log_text(launched.root)
            match = LIGHTPANDA_LISTENING.search(log)
            if match is not None:
                return int(match.group(1))
            code = launched.process.poll()
            if code is not None:
                detail = MSG_LOCAL_EXITED.format(code=code)
            elif time.monotonic() >= deadline:
                detail = MSG_LOCAL_STARTUP_TIMEOUT.format(timeout=LOCAL_BROWSER_STARTUP_TIMEOUT)
            else:
                time.sleep(LOCAL_BROWSER_STARTUP_POLL)
                continue
            tail = log[-LOCAL_BROWSER_LOG_TAIL:].strip()
            if tail:
                detail = MSG_LOCAL_LOG_TAIL.format(detail=detail, tail=tail)
            raise ProviderError(self.name, MSG_LOCAL_DID_NOT_START.format(path=executable, detail=detail))


def find_lightpanda(explicit: str | None = None) -> str:
    """The ``lightpanda`` binary the provider runs: ``explicit``, else ``LIGHTPANDA_PATH``, else the one on ``PATH``.

    Raises:
        ConfigurationError: If a named path is not an executable file, or none is named and none is on ``PATH``.
    """
    for value, source in (
        (explicit, LOCAL_BROWSER_PATH_OPTION),
        (os.environ.get(ENV_LIGHTPANDA_PATH), ENV_LIGHTPANDA_PATH),
    ):
        if value:
            # ``which`` keeps a relative path's directory, so PATH is never searched for a named one.
            found = shutil.which(os.path.expanduser(value))
            if found is None:
                raise ConfigurationError(MSG_LIGHTPANDA_BAD_PATH.format(path=value, source=source))
            return found
    found = shutil.which(LIGHTPANDA_COMMAND)
    if found is None:
        raise ConfigurationError(MSG_LIGHTPANDA_NOT_FOUND.format(env_var=ENV_LIGHTPANDA_PATH))
    return found


def lightpanda_installed() -> bool:
    """Whether :func:`find_lightpanda` finds a binary, so the provider can run here."""
    try:
        find_lightpanda()
    except ConfigurationError:
        return False
    return True
