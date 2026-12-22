"""The master key: 32 bytes in base64, read from ``secrets.master_key`` or a 0600 file in the data folder."""

from __future__ import annotations

import base64
import binascii
import os
import sys
from collections.abc import Mapping
from contextlib import suppress
from pathlib import Path

from web_router_gateway.config import GatewayConfig, resolve
from web_router_gateway.constants import PROG, REF_FILE
from web_router_gateway.errors import GatewayConfigError
from web_router_gateway.secrets.constants import (
    KEY_BYTES,
    KEY_FILE,
    MSG_BAD_KEY,
    MSG_KEY_CREATED,
    MSG_KEY_EXPOSED,
    MSG_KEY_NOT_CREATED,
)
from web_router_gateway.storage.url import data_dir


def default_path(config: GatewayConfig) -> Path:
    return data_dir(config).resolve() / KEY_FILE


def read(config: GatewayConfig, environ: Mapping[str, str] | None = None) -> bytes:
    """The key itself. Raises :class:`GatewayConfigError`, without the value, if it is absent or malformed."""
    reference = config.secrets.master_key
    if reference is None:
        path = default_path(config)
        with suppress(OSError):  # a file that cannot be read is reported below
            if os.name == "posix" and path.stat().st_mode & 0o077:
                raise GatewayConfigError(MSG_KEY_EXPOSED.format(path=path))
        reference = f"{REF_FILE}{path}"
    text = resolve(reference, environ).get_secret_value()
    try:
        key = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise GatewayConfigError(MSG_BAD_KEY) from None
    if len(key) != KEY_BYTES:
        raise GatewayConfigError(MSG_BAD_KEY)
    return key


def create_default(config: GatewayConfig) -> None:
    """Write a new key to the default file, for its owner only, and say so; a file already there is left alone."""
    path = default_path(config)
    try:
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            return
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(base64.b64encode(os.urandom(KEY_BYTES)) + b"\n")
            handle.flush()
            os.fsync(handle.fileno())  # on disk before anything is encrypted with it
        if os.name == "posix":  # the folder's entry for the file too, or a power cut could still lose it
            folder = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(folder)
            finally:
                os.close(folder)
    except OSError as exc:
        reason = exc.strerror or type(exc).__name__
        raise GatewayConfigError(MSG_KEY_NOT_CREATED.format(path=path, reason=reason)) from None
    print(f"{PROG}: {MSG_KEY_CREATED.format(path=path)}", file=sys.stderr)
