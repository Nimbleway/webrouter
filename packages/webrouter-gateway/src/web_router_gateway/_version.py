"""The installed version, read from the distribution so the package's ``pyproject.toml`` holds the only copy."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from web_router_gateway.constants import DISTRIBUTION

try:
    __version__ = version(DISTRIBUTION)
except PackageNotFoundError:  # imported from a checkout that never installed the distribution
    __version__ = "0+unknown"
