"""Vendor credentials the Gateway stores itself: encrypted under a master key its database does not hold."""

from __future__ import annotations

from web_router_gateway.secrets.vault import SecretsError, bootstrap, unlock

__all__ = ["SecretsError", "bootstrap", "unlock"]
