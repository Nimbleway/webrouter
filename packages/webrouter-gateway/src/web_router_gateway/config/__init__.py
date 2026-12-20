"""gateway.yaml: the schema, the loader and secret references. See the package's ``README.md``."""

from __future__ import annotations

from web_router_gateway.config.loader import LoadedConfig, load_config
from web_router_gateway.config.refs import SecretRef, resolve
from web_router_gateway.config.schema import GatewayConfig

__all__ = ["GatewayConfig", "LoadedConfig", "SecretRef", "load_config", "resolve"]
