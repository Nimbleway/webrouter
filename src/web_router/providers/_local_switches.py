"""The command line a ``local`` browser is launched with."""

from __future__ import annotations

from typing import Any

from web_router.constants import (
    LOCAL_BROWSER_ARGS,
    LOCAL_BROWSER_HEADLESS_ARG,
    LOCAL_BROWSER_RESERVED_SWITCHES,
    LOCAL_BROWSER_START_URL,
    LOCAL_BROWSER_SWITCH_ARG,
    LOCAL_BROWSER_SWITCH_VALUE_ARG,
    LOCAL_BROWSER_VIEWPORT_SWITCHES,
    MSG_LOCAL_RESERVED_SWITCH,
    MSG_LOCAL_VIEWPORT_SWITCH,
)
from web_router.constants_local import LOCAL_PROFILE_DIRECTORY_SWITCH
from web_router.exceptions import ConfigurationError
from web_router.types import BrowserRequest


def browser_arguments(request: BrowserRequest) -> list[str]:
    """The switches a request asks for, then the page to start on."""
    arguments = list(LOCAL_BROWSER_ARGS)
    if request.headless is not False:
        arguments.append(LOCAL_BROWSER_HEADLESS_ARG)
    if request.profile is not None and LOCAL_PROFILE_DIRECTORY_SWITCH in map(switch_name, request.provider_options):
        raise ConfigurationError(MSG_LOCAL_RESERVED_SWITCH.format(names=LOCAL_PROFILE_DIRECTORY_SWITCH))
    if request.viewport is not None:
        emitted = {switch_name(key) for key, value in request.provider_options.items() if _emits(value)}
        sizing = sorted(emitted & LOCAL_BROWSER_VIEWPORT_SWITCHES)
        if sizing:
            raise ConfigurationError(MSG_LOCAL_VIEWPORT_SWITCH.format(names=", ".join(sizing)))
    arguments.extend(_switches(request.provider_options))
    arguments.append(LOCAL_BROWSER_START_URL)
    return arguments


def switch_name(key: str) -> str:
    """The switch's bare name, however it was spelled."""
    # Chrome reads `-x`, `--x` and `--x=1` alike, and matches case-insensitively on Windows.
    return key.lstrip("-").split("=", 1)[0].lower()


def _emits(value: Any) -> bool:
    # `False` and `None` switch an option off by leaving it out of the command.
    return value is not None and value is not False


def _switches(options: dict[str, Any]) -> list[str]:
    reserved = sorted({switch_name(key) for key in options} & LOCAL_BROWSER_RESERVED_SWITCHES)
    if reserved:
        raise ConfigurationError(MSG_LOCAL_RESERVED_SWITCH.format(names=", ".join(reserved)))
    switches = []
    for key, value in options.items():
        if not _emits(value):
            continue
        template = LOCAL_BROWSER_SWITCH_ARG if value is True else LOCAL_BROWSER_SWITCH_VALUE_ARG
        switches.append(template.format(name=key.lstrip("-"), value=value))
    return switches
