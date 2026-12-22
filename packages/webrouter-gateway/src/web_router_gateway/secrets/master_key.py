"""The master key: 32 bytes in base64, read from the reference ``secrets.master_key`` names. Never created here."""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping

from web_router_gateway.config import GatewayConfig, resolve
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.secrets.constants import KEY_BYTES, MSG_BAD_KEY, MSG_KEY_UNSET


def read(config: GatewayConfig, environ: Mapping[str, str] | None = None) -> bytes:
    """The key itself. Raises :class:`GatewayConfigError`, without the value, if it is absent or malformed."""
    if config.secrets.master_key is None:
        raise GatewayConfigError(MSG_KEY_UNSET)
    text = resolve(config.secrets.master_key, environ).get_secret_value()
    try:
        key = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise GatewayConfigError(MSG_BAD_KEY) from None
    if len(key) != KEY_BYTES:
        raise GatewayConfigError(MSG_BAD_KEY)
    return key
