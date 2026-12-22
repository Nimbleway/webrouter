"""Vendor credentials the Gateway stores itself: encrypted in its database under a master key kept elsewhere."""

from __future__ import annotations

from web_router_gateway.secrets.vault import SecretsError, Vault, bootstrap, unlock

__all__ = ["SecretsError", "Vault", "bootstrap", "unlock"]
