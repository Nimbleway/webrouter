"""Lightpanda browser: the command it runs, how its endpoint is read, and the messages it raises.

Checked against ``lightpanda serve --help`` of release 1.0.10 (github.com/lightpanda-io/browser).
"""

from __future__ import annotations

import re
from typing import Final

from web_router.types_provider import Provider

PROVIDER_LIGHTPANDA: Final = Provider.LIGHTPANDA.value

ENV_LIGHTPANDA_PATH: Final = "LIGHTPANDA_PATH"
"""Where the ``lightpanda`` binary is, when it is not on ``PATH``. A path, not a secret."""

ENV_LIGHTPANDA_DISABLE_TELEMETRY: Final = "LIGHTPANDA_DISABLE_TELEMETRY"
"""Lightpanda's own switch: the binary sends usage telemetry unless this is set, to any value (``false`` included)."""
LIGHTPANDA_TELEMETRY_DISABLED: Final = "true"

LIGHTPANDA_COMMAND: Final = "lightpanda"
"""The executable looked up on ``PATH`` when neither ``executable_path`` nor ``LIGHTPANDA_PATH`` names one."""

LIGHTPANDA_SERVE_ARGV: Final = ("serve", "--host", "127.0.0.1", "--port", "0")
"""Loopback only, and port 0: the binary picks a free port and logs it, so two sessions never race for one."""

LIGHTPANDA_LISTENING: Final = re.compile(r'"server running" address=127\.0\.0\.1:(\d+)')
"""The line ``serve`` logs once it accepts connections, with the port it picked."""

LIGHTPANDA_TEMP_PREFIX: Final = "web-router-lightpanda-"

MSG_LIGHTPANDA_NOT_FOUND: Final = (
    "no `lightpanda` binary found. Install a release from https://github.com/lightpanda-io/browser/releases, "
    "put it on PATH, or name it with executable_path or {env_var}."
)
MSG_LIGHTPANDA_BAD_PATH: Final = "lightpanda: {path!r} from {source} is not an executable file."
MSG_LIGHTPANDA_HEADED: Final = "Lightpanda draws no window, so it runs headless only: leave headless unset or True."
MSG_LIGHTPANDA_NO_PROVIDER_OPTIONS: Final = (
    "lightpanda passes no provider_options on: its own `serve` flags are not mapped, and some of them "
    "(the host, the port) would move the endpoint this provider reads."
)
