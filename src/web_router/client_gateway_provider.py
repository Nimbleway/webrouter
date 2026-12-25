"""The provider names a call in Gateway mode may carry, checked before anything is sent.

Only a name no Gateway serves is refused here. Whether it knows the vendor or the mode is the Gateway's to say: its
version, and the vendors its team allows, may differ from this library's. So no provider class is looked up, and
Gateway mode needs no vendor's extra installed.
"""

from __future__ import annotations

from web_router.constants import DELEGATING_PROVIDERS, PROVIDER_MAX
from web_router.constants_gateway import (
    MSG_GATEWAY_LIVE_DATA_NAME,
    MSG_GATEWAY_LOCAL_BROWSER,
    MSG_GATEWAY_PROVIDER_NAME,
)
from web_router.constants_modes import ID_SEP, TOOLS
from web_router.exceptions import ConfigurationError
from web_router.types import Provider, provider_name


def gateway_provider(method: str, provider: str) -> str:
    """``provider`` as it is sent for ``method``.

    Raises:
        ConfigurationError: for a name no Gateway serves ``method`` with.
    """
    name = provider_name(provider)
    if method == "open_browser":
        served, message = name == Provider.LOCAL, MSG_GATEWAY_LOCAL_BROWSER
    elif method == "live_data":  # a source belongs to one vendor, and has no modes
        served = name not in {"", *DELEGATING_PROVIDERS} and ID_SEP not in name
        message = MSG_GATEWAY_LIVE_DATA_NAME
    else:
        served, message = _names_a_backend(method, name), MSG_GATEWAY_PROVIDER_NAME
    if not served:
        raise ConfigurationError(message.format(method=method, provider=name))
    return name


def _names_a_backend(method: str, name: str) -> bool:
    """Whether ``name`` is ``[method:]backend[:mode]``, and not ``max``: a Gateway never races vendors."""
    parts = name.split(ID_SEP)
    if len(parts) > 1 and parts[0] in TOOLS and parts.pop(0) != method:
        return False
    return len(parts) <= 2 and all(parts) and parts[0] != PROVIDER_MAX
