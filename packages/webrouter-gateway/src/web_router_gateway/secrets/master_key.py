"""The master keys: 32 bytes in base64 each, read from the references under ``secrets``. Never created here."""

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
    return _decoded("master_key", config.secrets.master_key, environ)


def held(config: GatewayConfig, environ: Mapping[str, str] | None = None) -> tuple[bytes, ...]:
    """Every key configured: :func:`read`'s first, then ``secrets.previous_master_key`` while a rotation needs it."""
    current, previous = read(config, environ), config.secrets.previous_master_key
    return (current,) if previous is None else (current, _decoded("previous_master_key", previous, environ))


def _decoded(setting: str, reference: str, environ: Mapping[str, str] | None) -> bytes:
    text = resolve(reference, environ).get_secret_value()
    try:
        key = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise GatewayConfigError(MSG_BAD_KEY.format(setting=setting)) from None
    if len(key) != KEY_BYTES:
        raise GatewayConfigError(MSG_BAD_KEY.format(setting=setting))
    return key
