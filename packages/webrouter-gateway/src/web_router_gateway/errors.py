"""The one error the Gateway's configuration raises: its message is safe to print, and never holds a secret."""

from __future__ import annotations


class GatewayConfigError(Exception):
    """gateway.yaml, the environment or a secret reference is wrong; the message says where and why."""


def read_error_reason(exc: OSError | UnicodeDecodeError) -> str:
    """Why a file could not be read, without its contents: the OS reason, else the kind of error."""
    return exc.strerror if isinstance(exc, OSError) and exc.strerror else type(exc).__name__
