"""The master key ``up`` derives its request digest key from: 32 random bytes in base64 in ``secrets.master_key``.

The digester applies its own label to it, so the same operator secret can serve other uses under other labels.
``up`` never creates a key and never falls back to a random one: a key that changed between runs would make every
retry of an earlier request unverifiable. No message here holds the key.
"""

from __future__ import annotations

import base64
import binascii
from collections.abc import Mapping

from web_router_gateway.config import GatewayConfig, resolve
from web_router_gateway.errors import GatewayConfigError

KEY_BYTES = 32
MSG_BAD_KEY = f"the master key must be {KEY_BYTES} random bytes in base64, as `openssl rand -base64 32` prints"
MSG_NO_KEY = (
    "set secrets.master_key, or WEB_ROUTER_GATEWAY_MASTER_KEY, to 32 random bytes in base64: "
    "`openssl rand -base64 32` prints one"
)


def read_master_key(config: GatewayConfig, environ: Mapping[str, str] | None = None) -> bytes:
    """The key itself. Raises :class:`GatewayConfigError`, without the value, if it is absent or malformed."""
    if config.secrets.master_key is None:
        raise GatewayConfigError(MSG_NO_KEY)
    text = resolve(config.secrets.master_key, environ).get_secret_value()
    try:
        key = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise GatewayConfigError(MSG_BAD_KEY) from None
    if len(key) != KEY_BYTES:
        raise GatewayConfigError(MSG_BAD_KEY)
    return key
