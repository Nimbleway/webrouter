"""The provider names a call in Gateway mode may carry, checked before anything is sent.

Only a name no Gateway serves is refused here. Whether it knows the vendor or the mode is the Gateway's to say: its
version, and the vendors its team allows, may differ from this library's. So no provider class is looked up, and
Gateway mode needs no vendor's extra installed.
"""

from __future__ import annotations

from typing import Any

from web_router.constants import DELEGATING_PROVIDERS, PROVIDER_AUTO, PROVIDER_LOCAL, PROVIDER_MAX
from web_router.constants_gateway import (
    GATEWAY_ACCEPTS,
    GOAL_METHODS,
    MSG_GATEWAY_LIVE_DATA_NAME,
    MSG_GATEWAY_LOCAL_BROWSER,
    MSG_GATEWAY_PROVIDER_NAME,
    RETRY_KEY,
)
from web_router.constants_modes import ID_SEP, MSG_ID_SHAPE, TOOLS
from web_router.exceptions import ConfigurationError
from web_router.providers._pinning import backend_of
from web_router.types import provider_name
from web_router.types_vendor import vendor_names


def both_names(method: str, bound: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """A call's bound arguments as the caller named them, and with the vendor names read as the ``provider`` ones.

    Raises:
        TypeError: for both names of one option, or a keyword the method does not take.
    """
    given = {name: value for name, value in bound.items() if name not in {"self", "names"}}
    names = bound.get("names", {})
    own = ({"optimize_for"} if method in GOAL_METHODS else set()) | (GATEWAY_ACCEPTS[method] & {RETRY_KEY})
    vendor: Any = {name: value for name, value in names.items() if name not in own}
    provider, options = vendor_names(given.get("provider"), given.get("provider_options"), vendor)
    read = {"provider": provider, "provider_options": options, RETRY_KEY: names.get(RETRY_KEY)}
    return given | names, given | read


def default_for(method: str, default: str) -> str:
    """The router's ``default`` for a ``method`` call naming no provider: its mode is for search only.

    As on a direct router, except for ``answer``: that one looks at the keys it holds, which only the Gateway knows.
    """
    return default if method == "search" else backend_of(default)


def well_formed(default: str) -> str:
    """``default``, once it reads as ``[method:]backend[:mode]``; a direct router refuses another as it is built too."""
    parts = default.split(ID_SEP)
    if not all(parts) or len(parts) > (3 if parts[0] in TOOLS else 2):
        raise ConfigurationError(MSG_ID_SHAPE.format(text=default))
    return default


def gateway_provider(method: str, provider: str) -> str:
    """``provider`` as it is sent for ``method``.

    Raises:
        ConfigurationError: for a name no Gateway serves ``method`` with.
    """
    name = provider_name(provider)
    if method == "open_browser":
        served, message = name == PROVIDER_LOCAL, MSG_GATEWAY_LOCAL_BROWSER
    elif method == "live_data":  # a source belongs to one vendor, and has no modes
        served = name not in {"", PROVIDER_LOCAL, *DELEGATING_PROVIDERS} and ID_SEP not in name
        message = MSG_GATEWAY_LIVE_DATA_NAME
    else:
        served, message = _names_a_backend(method, name), MSG_GATEWAY_PROVIDER_NAME
    if not served:
        raise ConfigurationError(message.format(method=method, provider=name))
    return name


def _names_a_backend(method: str, name: str) -> bool:
    """Whether ``name`` is ``[method:]backend[:mode]``, and one a Gateway can serve ``method`` with.

    It never races vendors (``max``) and never runs this machine's browser (``local``). ``auto`` takes no mode, as a
    Gateway runs it on the team's routing profile and holds its budget for that one order.
    """
    parts = name.split(ID_SEP)
    if len(parts) > 1 and parts[0] in TOOLS and parts.pop(0) != method:
        return False
    if parts[0] == PROVIDER_AUTO:
        return len(parts) == 1
    return len(parts) <= 2 and all(parts) and parts[0] not in {PROVIDER_LOCAL, PROVIDER_MAX}
