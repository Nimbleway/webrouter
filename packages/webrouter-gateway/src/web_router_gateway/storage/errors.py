"""The one error the Gateway's storage raises: its message says what to do next, and never holds a secret."""

from __future__ import annotations


class GatewayStoreError(Exception):
    """The database cannot be opened, owned, migrated or served; the message names the fix."""
